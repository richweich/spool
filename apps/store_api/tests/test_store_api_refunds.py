"""Refunds (S6, ADR-0030): someone gives money back in Stripe's Dashboard and the store hears of it
from `refund.created`. Once the refunds add up to what was taken, the sale is undone like a lost
dispute; before that the order is only `partially_refunded`. Real Postgres, on the flower tests'
fixed clock."""

import json
from datetime import timedelta
from typing import Any

import pytest
from conftest import LAMP, Sql
from fastapi.testclient import TestClient
from test_store_api_checkout import save_address
from test_store_api_disputes import dispute_event, events, order_status, stripe_payment
from test_store_api_emails import FakeMailer
from test_store_api_flowers import FRIDAY, GERMANY, florist
from test_store_api_gift_cards import CARD_50, SAM, checkout, gift_emails, put_in_cart, shop
from test_store_api_pay import pay
from test_store_api_review_hold import mixed_order
from test_store_api_webhooks import Clock, intent_event, send, work

from payguard.common import schemas
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = ["florist", "mixed_order", "shop"]
pytestmark = pytest.mark.integration

NOW = Clock(FRIDAY)


def refund_event(
    event_id: str,
    intent_id: str | None,
    amount: int,
    *,
    refund_id: str = "re_1",
    reason: str | None = "requested_by_customer",
) -> dict[str, Any]:
    return {
        "id": event_id,
        "object": "event",
        "type": "refund.created",
        "data": {
            "object": {
                "id": refund_id,
                "object": "refund",
                "amount": amount,  # Stripe: this refund, in cents
                "currency": "usd",
                "charge": "ch_1",
                "payment_intent": intent_id,
                "reason": reason,
                "status": "succeeded",
            }
        },
    }


@pytest.fixture
def bought(shop: TestClient, sql: Sql, db_settings: Settings) -> str:
    """The $40 lamp (to Germany) and a $50 e-gift card for Sam, paid by card, the card's code
    emailed. Returns the payment, as if Stripe had made it."""
    put_in_cart(shop, CARD_50, LAMP)
    order_id = checkout(shop, save_address(shop, GERMANY), gift_cards=SAM).json()["id"]
    assert pay(shop, order_id).json()["status"] == "paid"
    assert len(gift_emails(db_settings, FakeMailer(), FRIDAY)) == 1
    return stripe_payment(sql, order_id)


def taken(sql: Sql) -> int:
    [(cents,)] = sql("SELECT amount_cents FROM payments")
    return int(cents)


def card_left(sql: Sql) -> int:
    [(cents,)] = sql("SELECT COALESCE(sum(amount_cents), 0) FROM gift_card_ledger")
    return int(cents)


def published(sql: Sql, event_type: str) -> list[Any]:
    rows = sql("SELECT value FROM outbox_events ORDER BY id")
    parsed = [schemas.parse_store_event(json.dumps(value)) for (value,) in rows]
    return [e.payload for e in parsed if e.event_type == event_type]


def test_a_full_refund_undoes_the_sale(
    bought: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    send(shop, refund_event("evt_1", bought, taken(sql), reason="fraudulent"))
    assert work(db_settings, NOW) == 1

    assert events(sql) == [("evt_1", "processed")]
    assert order_status(sql, bought) == "refunded"
    assert sql("SELECT status FROM shipments") == [("canceled",)]  # it hadn't left
    assert card_left(sql) == 0
    [voided] = published(sql, "gift_card.voided")
    assert (voided.reason, voided.amount_cents) == ("refund", 5000)
    [(order_id,)] = sql("SELECT id FROM orders")
    order = shop.get(f"/api/orders/{order_id}").json()
    assert (order["status"], [card["status"] for card in order["gift_cards"]]) == (
        "refunded",
        ["voided"],  # what the buyer sees: not "issued", with nothing left on it
    )
    [refunded] = published(sql, "payment.refunded")
    assert (refunded.amount_cents, refunded.full, refunded.reason) == (
        taken(sql),
        True,
        "fraudulent",
    )
    assert sql("SELECT provider_refund_id, amount_cents, reason FROM refunds") == [
        ("re_1", taken(sql), "fraudulent")
    ]


def test_a_partial_refund_is_only_recorded(
    bought: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    """Late flowers, a chipped lamp: the customer keeps what they bought."""
    shipments = sql("SELECT status, next_move_at FROM shipments")
    send(shop, refund_event("evt_1", bought, 1000))
    work(db_settings, NOW)

    assert order_status(sql, bought) == "partially_refunded"
    assert sql("SELECT status, next_move_at FROM shipments") == shipments  # still on its way
    assert card_left(sql) == 5000
    assert published(sql, "gift_card.voided") == []
    [refunded] = published(sql, "payment.refunded")
    assert (refunded.amount_cents, refunded.full, refunded.reason) == (
        1000,
        False,
        "requested_by_customer",
    )


def test_partial_refunds_that_add_up_to_everything_undo_the_sale(
    bought: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    send(shop, refund_event("evt_1", bought, 1000, refund_id="re_1"))
    send(shop, refund_event("evt_2", bought, taken(sql) - 1000, refund_id="re_2", reason=None))
    work(db_settings, NOW)

    assert order_status(sql, bought) == "refunded"
    assert card_left(sql) == 0
    assert [(r.amount_cents, r.full) for r in published(sql, "payment.refunded")] == [
        (1000, False),
        (taken(sql) - 1000, True),
    ]


def test_the_same_refund_counts_once(
    bought: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    """Stripe can deliver an event twice, even under a new event ID (a resend): the refund's
    own ID is what counts. Two $10 refunds twice each are $20, not $40."""
    for number, refund_id in enumerate(["re_1", "re_2", "re_1", "re_2"]):
        send(shop, refund_event(f"evt_{number}", bought, 1000, refund_id=refund_id))
    work(db_settings, NOW)

    assert {status for _, status in events(sql)} == {"processed"}
    assert sql("SELECT sum(amount_cents) FROM refunds") == [(2000,)]
    assert len(published(sql, "payment.refunded")) == 2
    assert order_status(sql, bought) == "partially_refunded"


def test_a_refund_that_overtakes_its_payment_waits_for_it(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    order_id = checkout(shop, gift_cards=SAM).json()["id"]
    assert pay(shop, order_id, "fake_3ds").json()["status"] == "requires_action"
    intent_id = stripe_payment(sql, order_id)

    send(shop, refund_event("evt_refund", intent_id, 5000))
    work(db_settings, NOW)
    assert events(sql) == [("evt_refund", "pending")]

    send(shop, intent_event("evt_paid", "succeeded", intent_id))
    work(db_settings, Clock(FRIDAY + timedelta(minutes=1)))
    assert {status for _, status in events(sql)} == {"processed"}
    assert order_status(sql, intent_id) == "refunded"
    assert sql("SELECT status FROM gift_cards") == [("canceled",)]  # never sent


def test_a_box_on_its_way_is_gone(
    bought: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    sql("UPDATE shipments SET status = 'shipped'")
    send(shop, refund_event("evt_1", bought, taken(sql)))
    work(db_settings, NOW)
    assert order_status(sql, bought) == "refunded"
    assert sql("SELECT status FROM shipments") == [("shipped",)]


def test_a_refund_of_a_disputed_payment_leaves_it_disputed(
    bought: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    send(shop, dispute_event("evt_dispute", bought))
    work(db_settings, NOW)
    send(shop, refund_event("evt_refund", bought, taken(sql)))
    work(db_settings, NOW)

    assert {status for _, status in events(sql)} == {"processed"}
    assert order_status(sql, bought) == "disputed"
    assert [r.full for r in published(sql, "payment.refunded")] == [True]
    assert len(published(sql, "gift_card.voided")) == 1  # the dispute's


def test_a_dispute_after_a_partial_refund_undoes_the_sale(
    bought: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    send(shop, refund_event("evt_refund", bought, 1000))
    work(db_settings, NOW)
    send(shop, dispute_event("evt_dispute", bought))
    work(db_settings, NOW)
    assert order_status(sql, bought) == "disputed"
    assert card_left(sql) == 0


def test_a_dispute_after_a_full_refund_needs_a_person(
    bought: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    """The customer has their money back and their bank takes it again: paid back twice."""
    send(shop, refund_event("evt_refund", bought, taken(sql)))
    work(db_settings, NOW)
    send(shop, dispute_event("evt_dispute", bought))
    work(db_settings, NOW)
    assert dict(events(sql)) == {"evt_refund": "processed", "evt_dispute": "failed"}
    assert order_status(sql, bought) == "refunded"


def test_a_refund_of_money_held_for_review_needs_a_person(
    mixed_order: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    """Held, not taken: a refund means someone took it outside the store (Stripe's Dashboard)."""
    assert pay(shop, mixed_order).json()["status"] == "in_review"
    send(shop, refund_event("evt_1", stripe_payment(sql, mixed_order), 1000))
    work(db_settings, NOW)

    assert events(sql) == [("evt_1", "failed")]
    assert sql("SELECT status FROM orders") == [("in_review",)]
    assert sql("SELECT count(*) FROM refunds") == [(0,)]


def test_a_refund_of_something_else_is_ignored(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    send(shop, refund_event("evt_1", None, 1000))
    work(db_settings, NOW)
    assert events(sql) == [("evt_1", "processed")]
    assert sql("SELECT count(*) FROM refunds") == [(0,)]
