"""Gift cards write their events to the outbox: issued when the code is emailed, every balance
check and wrong code at checkout, redeemed when the order they pay is paid, voided by an admin
or a dispute. Real Postgres, on the flower tests' fixed clock."""

import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_admin import admin, void
from test_store_api_disputes import dispute_event, stripe_payment
from test_store_api_flowers import FRIDAY, florist
from test_store_api_gift_card_balance import WRONG, visitor
from test_store_api_gift_cards import SAM, shop
from test_store_api_pay import pay
from test_store_api_redemption import address, card_id, checkout, code, quote, sam
from test_store_api_webhooks import Clock, send, work

from payguard.common import schemas as events
from store_api.hashing import keyed_hash
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = ["address", "admin", "card_id", "code", "florist", "sam", "shop", "visitor"]
pytestmark = pytest.mark.integration


def card_events(sql: Sql, event_type: str) -> list[Any]:
    rows = sql("SELECT value FROM outbox_events ORDER BY id")
    parsed = [events.parse_store_event(json.dumps(value)) for (value,) in rows]
    return [e for e in parsed if e.event_type == event_type]


def hashed(settings: Settings, value: object) -> str:
    return keyed_hash(settings.identifier_hmac_key.get_secret_value(), str(value))


def buyer_hash(sql: Sql, settings: Settings) -> str:
    [(user_id,)] = sql("SELECT o.user_id FROM orders o JOIN gift_cards g ON g.order_id = o.id")
    return hashed(settings, user_id)


def test_a_card_is_published_once_when_its_code_is_emailed(
    card_id: uuid.UUID, sql: Sql, clean_state: Settings
) -> None:
    [issued] = card_events(sql, "gift_card.issued")
    assert isinstance(issued, events.GiftCardIssuedEvent)
    assert (issued.payload.gift_card_id, issued.payload.amount_cents) == (card_id, 5000)
    assert issued.event_time == FRIDAY
    assert issued.payload.user_id_hash == buyer_hash(sql, clean_state)
    # The recipient's email as a hash, normalized like logins: it joins with login_events.
    assert issued.payload.recipient_email_hash == hashed(clean_state, SAM["recipient_email"])


def test_balance_checks_and_wrong_codes_are_published(
    visitor: TestClient, code: str, card_id: uuid.UUID, sql: Sql
) -> None:
    assert visitor.post("/api/gift-cards/balance", json={"code": code}).status_code == 200
    assert visitor.post("/api/gift-cards/balance", json={"code": WRONG}).status_code == 400

    checks = card_events(sql, "gift_card.balance_checked")
    assert [(c.payload.source, c.payload.gift_card_id, c.payload.found) for c in checks] == [
        ("balance", card_id, True),
        ("balance", None, False),  # what was typed is never published
    ]
    assert all(c.payload.user_id_hash is None for c in checks)  # a visitor
    assert WRONG not in json.dumps([value for (value,) in sql("SELECT value FROM outbox_events")])


def test_a_wrong_code_at_checkout_is_published(sam: TestClient, address: str, sql: Sql) -> None:
    assert quote(sam, address, WRONG).status_code == 400  # the checkout page's quote
    [check] = card_events(sql, "gift_card.balance_checked")
    assert (check.payload.source, check.payload.found) == ("checkout", False)
    assert check.payload.user_id_hash is not None


def test_paying_the_order_publishes_what_the_card_paid(
    sam: TestClient, address: str, code: str, card_id: uuid.UUID, sql: Sql, clean_state: Settings
) -> None:
    order_id = checkout(sam, address, code).json()["id"]
    assert card_events(sql, "gift_card.redeemed") == []  # a hold isn't spent yet
    assert pay(sam, order_id).json()["status"] == "paid"

    [redeemed] = card_events(sql, "gift_card.redeemed")
    assert isinstance(redeemed, events.GiftCardRedeemedEvent)
    assert (redeemed.payload.gift_card_id, str(redeemed.payload.order_id)) == (card_id, order_id)
    assert redeemed.payload.amount_cents == 5000
    [(sam_id,)] = sql("SELECT id FROM users WHERE email = 'sam@example.com'")
    assert redeemed.payload.user_id_hash == hashed(clean_state, sam_id)  # who spent it


def test_an_admin_void_is_published_with_what_was_left(
    admin: TestClient, card_id: uuid.UUID, sql: Sql, clean_state: Settings
) -> None:
    assert void(admin, card_id).status_code == 200
    [voided] = card_events(sql, "gift_card.voided")
    assert isinstance(voided, events.GiftCardVoidedEvent)
    assert (voided.payload.gift_card_id, voided.payload.amount_cents) == (card_id, 5000)
    assert voided.payload.reason == "admin"
    assert voided.payload.user_id_hash == buyer_hash(sql, clean_state)
    assert void(admin, card_id).status_code == 409  # nothing left: no second event
    assert len(card_events(sql, "gift_card.voided")) == 1


def test_a_dispute_on_the_purchase_is_published_as_the_reason(
    shop: TestClient, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    [(order_id,)] = sql("SELECT order_id FROM gift_cards")
    intent_id = stripe_payment(sql, str(order_id))
    send(shop, dispute_event("evt_dispute", intent_id))
    assert work(db_settings, Clock(FRIDAY + timedelta(hours=1))) == 1

    [voided] = card_events(sql, "gift_card.voided")
    assert (voided.payload.reason, voided.payload.amount_cents) == ("dispute", 5000)
