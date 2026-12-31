"""Buying e-gift cards (S4): checkout, scheduling, and the email that carries the code
(ADR-0021). Real Postgres, on the flower tests' fixed clock: Friday 2027-01-08 15:00 UTC."""

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from typing import Any

import pytest
from conftest import LAMP, Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers
from test_store_api_cart_api import add
from test_store_api_checkout import save_address
from test_store_api_emails import FakeMailer, body, send_emails
from test_store_api_flowers import FRIDAY, GERMANY, florist
from test_store_api_pay import pay
from test_store_api_webhooks import Clock

from store_api.gift_cards import code_hash, send_at
from store_api.settings import Settings

__all__ = ["florist"]  # a fixture, imported so pytest finds it here too
pytestmark = pytest.mark.integration

CARD_50 = uuid.UUID("00000000-0000-0000-0000-0000000000c1")
SAM = {"recipient_email": "sam@example.com", "sender_name": "Alex"}
CODE = re.compile(r"SPOOL(-[2-9A-HJKMNP-TV-Z]{4}){4}")


@pytest.fixture
def shop(florist: TestClient, sql: Sql) -> TestClient:
    """The flower shop (signed up; peonies and a $40 lamp), plus a $50 e-gift card."""
    sql(
        "INSERT INTO products (id, slug, title, description, category, price_cents, fulfillment,"
        " image) VALUES (:id, 'gift-card-50', '$50 e-gift card', 'x', 'gift-cards', 5000,"
        " 'digital', '/x.svg')",
        {"id": CARD_50},
    )
    return florist


def put_in_cart(client: TestClient, *products: uuid.UUID) -> None:
    for product in products:
        add(client, product, headers=csrf_headers(client))


def quote(client: TestClient, address_id: str | None) -> Any:
    return client.post(
        "/api/cart/quote", json={"address_id": address_id}, headers=csrf_headers(client)
    )


def checkout(client: TestClient, address_id: str | None = None, **details: Any) -> Any:
    total = quote(client, address_id).json().get("total_cents", 0)
    return client.post(
        "/api/cart/checkout",
        json={"address_id": address_id, "expected_total_cents": total, **details},
        headers=csrf_headers(client),
    )


def buy(client: TestClient, **details: Any) -> str:
    response = checkout(client, gift_cards={**SAM, **details})
    assert response.status_code == 201, response.text
    order_id = str(response.json()["id"])
    assert pay(client, order_id).json()["status"] == "paid"
    return order_id


def gift_emails(settings: Settings, mailer: FakeMailer, now: datetime) -> list[EmailMessage]:
    """What the worker has sent the recipient once everything due at `now` is handled."""
    send_emails(settings, mailer, Clock(now))
    return [message for message in mailer.sent if message["To"] == SAM["recipient_email"]]


def code_in(message: EmailMessage) -> str:
    found = CODE.search(body(message, "plain"))
    assert found
    return found[0]


def test_a_gift_card_needs_no_address_and_pays_no_shipping(shop: TestClient, sql: Sql) -> None:
    put_in_cart(shop, CARD_50)

    shown = quote(shop, None).json()
    assert (shown["ship_to"], shown["deliveries"], shown["shipping_cents"]) == (None, 0, 0)
    assert shown["total_cents"] == 5000
    assert shown["gift_card_window"] == {"earliest": "2027-01-09", "latest": "2028-01-08"}

    order = checkout(shop, gift_cards={**SAM, "message": " Happy birthday! \n"}).json()
    assert order["ship_to"] is None
    assert order["gift_cards"]["message"] == "Happy birthday!"
    assert sql("SELECT count(*) FROM shipments") == [(0,)]
    assert sql(
        "SELECT status, initial_cents, recipient_email, sender_name, message, code_hash"
        " FROM gift_cards"
    ) == [("pending", 5000, "sam@example.com", "Alex", "Happy birthday!", None)]


def test_the_code_is_emailed_after_payment_and_only_its_hash_is_kept(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    order_id = buy(shop, message="Happy <b>birthday</b>\nLove, A.")

    mailer = FakeMailer()
    [message] = gift_emails(db_settings, mailer, FRIDAY)

    assert message["Subject"] == "Alex sent you a $50 Spool gift card"
    code = code_in(message)
    text, html = body(message, "plain"), body(message, "html")
    assert "  Happy <b>birthday</b>\n  Love, A." in text
    assert "Happy &lt;b&gt;birthday&lt;/b&gt;<br>Love, A." in html
    assert code in html
    assert sql("SELECT status, code_hash, code_last4, issued_at FROM gift_cards") == [
        ("issued", code_hash(code), code[-4:], FRIDAY)
    ]
    # The readable code is nowhere in the database, nor in the buyer's view or email.
    for table in ("gift_cards", "emails", "orders", "order_items"):
        assert sql(f"SELECT count(*) FROM {table} t WHERE t::text LIKE :c", {"c": f"%{code}%"}) == [  # noqa: S608
            (0,)
        ]
    detail = shop.get(f"/api/orders/{order_id}")
    assert code not in detail.text
    assert detail.json()["gift_cards"][0]["code_last4"] == code[-4:]
    [confirmation] = [m for m in mailer.sent if m is not message]
    assert "Your gift card goes to sam@example.com right away." in body(confirmation, "plain")
    assert "Shipping to" not in body(confirmation, "plain")
    assert code not in body(confirmation, "plain")


def test_a_scheduled_card_has_no_code_until_its_day(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    buy(shop, send_on="2027-02-14")
    morning = datetime(2027, 2, 14, 9, tzinfo=UTC)

    mailer = FakeMailer()
    assert gift_emails(db_settings, mailer, morning - timedelta(seconds=1)) == []
    assert sql("SELECT status, code_hash FROM gift_cards") == [("scheduled", None)]
    assert "goes to sam@example.com on February 14, 2027." in body(mailer.sent[0], "plain")

    assert len(gift_emails(db_settings, mailer, morning)) == 1
    assert sql("SELECT status FROM gift_cards") == [("issued",)]
    assert len(gift_emails(db_settings, mailer, morning + timedelta(days=30))) == 1  # just once


def test_each_card_has_its_own_code(shop: TestClient, sql: Sql, db_settings: Settings) -> None:
    put_in_cart(shop, CARD_50, CARD_50, CARD_50)
    buy(shop)
    codes = {code_in(message) for message in gift_emails(db_settings, FakeMailer(), FRIDAY)}
    assert len(codes) == 3
    assert {row[0] for row in sql("SELECT code_hash FROM gift_cards")} == set(map(code_hash, codes))


class LostAnswer(FakeMailer):
    """The first message arrives, but the worker never hears that it did."""

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)
        if len(self.sent) == 1:
            raise TimeoutError


def test_after_a_lost_answer_the_newest_email_has_the_working_code(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    buy(shop)
    sql("DELETE FROM emails WHERE kind = 'order_confirmation'")
    mailer = LostAnswer()

    gift_emails(db_settings, mailer, FRIDAY)
    assert sql("SELECT status, code_hash FROM gift_cards") == [("scheduled", None)]
    first, second = gift_emails(db_settings, mailer, FRIDAY + timedelta(minutes=1))

    assert code_in(first) != code_in(second)
    assert sql("SELECT code_hash FROM gift_cards") == [(code_hash(code_in(second)),)]
    # A mail client that hides messages with a repeated ID would hide the one that works.
    assert first["Message-ID"] != second["Message-ID"]


def test_an_unpaid_or_declined_order_sends_no_card(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    order_id = str(checkout(shop, gift_cards=SAM).json()["id"])
    assert gift_emails(db_settings, FakeMailer(), FRIDAY) == []

    pay(shop, order_id, "fake_declined")

    assert gift_emails(db_settings, FakeMailer(), FRIDAY) == []
    assert sql("SELECT status FROM gift_cards") == [("canceled",)]


def test_a_mixed_order_ships_the_lamp_and_emails_the_card(shop: TestClient, sql: Sql) -> None:
    put_in_cart(shop, CARD_50, LAMP)
    refused = quote(shop, None)
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "address_required"

    address_id = save_address(shop, GERMANY)
    order = checkout(shop, address_id, gift_cards=SAM).json()

    assert (order["shipping_cents"], order["total_cents"]) == (1800, 5000 + 4000 + 1800)
    # Only the lamp is in a shipment.
    assert sql(
        "SELECT p.slug, i.shipment_id IS NOT NULL FROM order_items i"
        " JOIN products p ON p.id = i.product_id ORDER BY p.slug"
    ) == [("gift-card-50", False), ("lamp", True)]


def test_promo_codes_dont_apply_to_gift_cards(shop: TestClient, sql: Sql) -> None:
    sql("INSERT INTO promo_codes (code, percent_off, max_uses, used) VALUES ('BIG25', 25, 5, 0)")
    put_in_cart(shop, CARD_50)
    applied = shop.put("/api/cart/promo", json={"code": "BIG25"}, headers=csrf_headers(shop))
    assert applied.json()["discount_cents"] == 0

    order = checkout(shop, gift_cards=SAM).json()
    assert (order["total_cents"], order["promo_code"]) == (5000, None)
    assert sql("SELECT used FROM promo_codes") == [(0,)]  # nothing discounted, no use spent

    put_in_cart(shop, LAMP)
    order = checkout(shop, save_address(shop, GERMANY), gift_cards=SAM).json()
    assert order["discount_cents"] == 1000  # 25% of the $40 lamp, not of the card
    assert sql("SELECT used FROM promo_codes") == [(1,)]


@pytest.mark.parametrize(
    ("details", "field"),
    [
        ({"recipient_email": "not an email"}, "gift_cards.recipient_email"),
        (
            {"recipient_email": "sam@example.com\nBcc: all@example.com"},
            "gift_cards.recipient_email",
        ),
        ({"sender_name": "  "}, "gift_cards.sender_name"),
        ({"sender_name": "Alex\nBcc: all@example.com"}, "gift_cards.sender_name"),
        ({"message": "x" * 251}, "gift_cards.message"),
    ],
)
def test_bad_details_name_their_field(
    shop: TestClient, details: dict[str, str], field: str
) -> None:
    put_in_cart(shop, CARD_50)
    refused = checkout(shop, gift_cards={**SAM, **details})
    assert refused.status_code == 422
    assert [f["field"] for f in refused.json()["error"]["fields"]] == [field]


@pytest.mark.parametrize("send_on", ["2027-01-07", "2028-01-09"], ids=["past", "too-far"])
def test_a_day_it_cant_be_sent_is_refused(shop: TestClient, sql: Sql, send_on: str) -> None:
    put_in_cart(shop, CARD_50)
    refused = checkout(shop, gift_cards={**SAM, "send_on": send_on})
    assert refused.json()["error"]["code"] == "gift_cards_invalid"
    assert sql("SELECT count(*) FROM orders") == [(0,)]


def test_details_go_with_a_gift_card_and_only_with_one(shop: TestClient) -> None:
    put_in_cart(shop, CARD_50)
    assert checkout(shop).json()["error"]["message"] == "Say who the gift card is for."
    shop.delete(
        f"/api/cart/items/{shop.get('/api/cart').json()['lines'][0]['id']}",
        headers=csrf_headers(shop),
    )
    put_in_cart(shop, LAMP)
    refused = checkout(shop, save_address(shop, GERMANY), gift_cards=SAM)
    assert refused.json()["error"]["message"] == "There is no gift card in your cart."


def test_a_code_matches_however_it_is_typed() -> None:
    code = "SPOOL-7K3M-Q9TX-2BHV-W4PC"
    for typed in [code.lower(), "7K3MQ9TX2BHVW4PC", " spool 7k3m q9tx 2bhv w4pc "]:
        assert code_hash(typed) == code_hash(code)
    assert code_hash("SPOOL-7K3M-Q9TX-2BHV-W4PD") != code_hash(code)


def test_today_means_right_away_and_a_later_day_its_morning() -> None:
    assert send_at(None, FRIDAY) == send_at(date(2027, 1, 8), FRIDAY) == FRIDAY
    assert send_at(date(2027, 1, 9), FRIDAY) == datetime(2027, 1, 9, 9, tzinfo=UTC)


@pytest.mark.parametrize("line_break", ["\r\n", "\n", "\r"])
def test_a_sender_name_cant_add_headers_to_the_email(
    shop: TestClient, sql: Sql, line_break: str
) -> None:
    """The name goes in the subject: with a line break in it, it could add a Bcc."""
    put_in_cart(shop, CARD_50)
    name = f"Eve{line_break}Bcc: many@example.com"
    refused = checkout(shop, gift_cards={**SAM, "sender_name": name})
    assert refused.status_code == 422, refused.text
    assert sql("SELECT count(*) FROM orders") == [(0,)]


def test_what_the_sender_typed_is_only_ever_text(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    name = "'; DROP TABLE users;--<b>"
    put_in_cart(shop, CARD_50)
    buy(shop, sender_name=name)
    [message] = gift_emails(db_settings, FakeMailer(), FRIDAY)
    assert name in str(message["Subject"])
    assert "<b>" not in body(message, "html")
    assert "&lt;b&gt;" in body(message, "html")
    assert sql("SELECT count(*) FROM users") == [(1,)]
