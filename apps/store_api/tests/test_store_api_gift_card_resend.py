"""Sending a lost gift card again (S4, ADR-0021): same address, new code, and the old code works
until the new one is sent. Real Postgres, on the flower tests' fixed clock."""

import uuid
from datetime import timedelta
from email.message import EmailMessage
from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_admin import ADMIN, admin, audit, void
from test_store_api_auth import csrf_headers
from test_store_api_emails import FakeMailer, body
from test_store_api_flowers import FRIDAY, florist
from test_store_api_gift_card_ledger import balance, enter
from test_store_api_gift_cards import (
    CARD_50,
    SAM,
    buy,
    code_in,
    gift_emails,
    put_in_cart,
    shop,
)
from test_store_api_gift_cards import checkout as checkout_cart
from test_store_api_redemption import (
    address,
    card_id,
    checkout,
    code,
    pay_without_card,
    quote,
    sam,
)

from store_api.settings import Settings
from store_api.worker import MAX_ATTEMPTS

# Fixtures, imported so pytest finds them here too.
__all__ = ["address", "admin", "card_id", "code", "florist", "sam", "shop"]
pytestmark = pytest.mark.integration


class DeadMailServer(FakeMailer):
    async def send(self, message: EmailMessage) -> None:
        raise ConnectionRefusedError


def resend(client: TestClient, gift_card_id: uuid.UUID, note: str = "Lost the email") -> Any:
    return client.post(
        f"/api/admin/gift-cards/{gift_card_id}/resend",
        json={"note": note},
        headers=csrf_headers(client),
    )


def check_balance(client: TestClient, code: str) -> Any:
    return client.post("/api/gift-cards/balance", json={"code": code}, headers=csrf_headers(client))


def refusal(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def test_the_new_code_replaces_the_old_one(
    admin: TestClient,
    sam: TestClient,
    address: str,
    code: str,
    card_id: uuid.UUID,
    sql: Sql,
    db_settings: Settings,
) -> None:
    sql("UPDATE products SET price_cents = 1200 WHERE slug = 'lamp'")  # $30 with shipping
    order_id = checkout(sam, address, code).json()["id"]
    assert pay_without_card(sam, order_id).json()["status"] == "paid"

    queued = resend(admin, card_id)
    assert queued.status_code == 200, queued.text
    assert queued.json()["email_status"] == "pending"
    assert audit(sql) == [(ADMIN, "gift_card.resend", card_id, "Lost the email", FRIDAY)]

    # The other email to Sam confirms the order above.
    [message] = [
        email
        for email in gift_emails(db_settings, FakeMailer(), FRIDAY)
        if "gift card" in email["Subject"]
    ]
    new = code_in(message)
    assert new != code
    assert message["To"] == SAM["recipient_email"]
    assert message["Subject"] == "A new code for your $50 Spool gift card"
    for part in ("plain", "html"):
        text = " ".join(body(message, part).split())
        assert "This code replaces the one we sent before, which no longer works." in text
        assert "There is $20.00 left on the card." in text

    assert refusal(check_balance(sam, code)) == (400, "gift_card_invalid")
    shown = check_balance(sam, new).json()
    assert (shown["code_last4"], shown["balance_cents"]) == (new[-4:], 2000)
    # Same card, same history: only its code changed.
    assert sql("SELECT count(*) FROM gift_card_ledger WHERE kind = 'issue'") == [(1,)]
    assert sql("SELECT status, issued_at FROM gift_cards") == [("issued", FRIDAY)]


def test_the_old_code_works_until_the_new_one_is_sent(
    admin: TestClient,
    sam: TestClient,
    address: str,
    code: str,
    card_id: uuid.UUID,
    sql: Sql,
    db_settings: Settings,
) -> None:
    resend(admin, card_id)
    assert gift_emails(db_settings, DeadMailServer(), FRIDAY) == []
    assert quote(sam, address, code).json()["gift_card"]["amount_cents"] == 5000
    assert gift_emails(db_settings, FakeMailer(), FRIDAY + timedelta(minutes=1)) != []
    assert refusal(quote(sam, address, code)) == (400, "gift_card_invalid")


def test_a_card_that_could_never_be_delivered_can_be_sent_again(
    admin: TestClient, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    buy(shop)
    now = FRIDAY
    for _ in range(MAX_ATTEMPTS):
        gift_emails(db_settings, DeadMailServer(), now)
        now += timedelta(hours=1)
    [found] = admin.get("/api/admin/gift-cards").json()
    assert (found["status"], found["email_status"]) == ("scheduled", "failed")

    assert resend(admin, uuid.UUID(found["id"])).status_code == 200
    gift_emails(db_settings, DeadMailServer(), FRIDAY)  # it gets all its tries again, not one
    [message] = gift_emails(db_settings, FakeMailer(), FRIDAY + timedelta(minutes=1))
    assert message["Subject"] == "Alex sent you a $50 Spool gift card"  # they never had a code
    assert balance(db_settings, uuid.UUID(found["id"])) == 5000


def test_a_click_too_many_sends_one_email(
    admin: TestClient, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    assert resend(admin, card_id).status_code == 200
    assert refusal(resend(admin, card_id)) == (409, "on_its_way")
    assert len(gift_emails(db_settings, FakeMailer(), FRIDAY)) == 1
    assert len(audit(sql)) == 1


def test_a_card_waiting_for_its_day_isnt_sent_early(
    admin: TestClient, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    buy(shop, send_on="2027-02-14")
    [(scheduled,)] = sql("SELECT id FROM gift_cards")
    assert refusal(resend(admin, scheduled)) == (409, "on_its_way")
    assert gift_emails(db_settings, FakeMailer(), FRIDAY) == []


@pytest.mark.parametrize("gone", ["voided", "spent"])
def test_a_card_worth_nothing_isnt_sent_again(
    admin: TestClient, card_id: uuid.UUID, sql: Sql, gone: str
) -> None:
    if gone == "voided":
        void(admin, card_id)
    else:
        enter(sql, card_id, "spend", -5000)
    assert refusal(resend(admin, card_id)) == (409, "nothing_to_send")


def test_a_card_whose_money_is_only_held_can_be_sent_again(
    admin: TestClient, sam: TestClient, address: str, code: str, card_id: uuid.UUID
) -> None:
    assert checkout(sam, address, code).status_code == 201  # holds all $50, not paid
    assert resend(admin, card_id).status_code == 200


def test_a_card_that_isnt_paid_or_doesnt_exist(
    admin: TestClient, shop: TestClient, sql: Sql
) -> None:
    put_in_cart(shop, CARD_50)
    assert checkout_cart(shop, gift_cards=SAM).status_code == 201
    [(pending,)] = sql("SELECT id FROM gift_cards")
    assert refusal(resend(admin, pending)) == (409, "nothing_to_send")
    assert refusal(resend(admin, uuid.uuid4())) == (404, "gift_card_not_found")


def test_voiding_a_card_stops_a_resend_that_is_waiting(
    admin: TestClient, card_id: uuid.UUID, code: str, sql: Sql, db_settings: Settings
) -> None:
    resend(admin, card_id)
    assert void(admin, card_id).status_code == 200
    assert gift_emails(db_settings, FakeMailer(), FRIDAY) == []
    assert sql("SELECT status FROM emails WHERE kind = 'gift_card'") == [("canceled",)]
