"""Sending an order as a gift (S3): checkout, the shipment's copy, the order view and the
confirmation email, against real Postgres. Text cleaning itself is unit-tested in
test_store_api_unit.py (`clean_text`)."""

from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_addresses import ROSE_ST
from test_store_api_auth import csrf_headers
from test_store_api_checkout import customer, save_address
from test_store_api_emails import FakeMailer, body, send_emails
from test_store_api_pay import pay

from store_api.settings import Settings

__all__ = ["customer"]  # a fixture, imported so pytest finds it here too
pytestmark = pytest.mark.integration

PARTNER = {**ROSE_ST, "name": "Sam Rivera"}  # the address book holds the partner's address


def gift_checkout(client: TestClient, gift: dict[str, Any] | None) -> Any:
    address_id = save_address(client, PARTNER)
    quote = client.post(
        "/api/cart/quote", json={"address_id": address_id}, headers=csrf_headers(client)
    ).json()
    request: dict[str, Any] = {
        "address_id": address_id,
        "expected_total_cents": quote["total_cents"],
    }
    if gift is not None:
        request["gift"] = gift
    return client.post("/api/cart/checkout", json=request, headers=csrf_headers(client))


def shipments(sql: Sql) -> list[tuple[bool, str | None, bool]]:
    return sql("SELECT is_gift, gift_message, hide_prices FROM shipments")


def test_a_gift_keeps_its_message_and_hides_prices(customer: TestClient, sql: Sql) -> None:
    response = gift_checkout(
        customer, {"message": "Happy anniversary!\r\nSee you in June ❤️  ", "hide_prices": True}
    )

    assert response.status_code == 201, response.text
    order = response.json()
    stored = "Happy anniversary!\nSee you in June ❤️"
    assert order["gift"] == {"message": stored, "hide_prices": True}
    assert shipments(sql) == [(True, stored, True)]
    [shipment] = customer.get(f"/api/orders/{order['id']}").json()["shipments"]
    assert (shipment["is_gift"], shipment["gift_message"], shipment["hide_prices"]) == (
        True,
        stored,
        True,
    )


def test_a_gift_needs_no_message(customer: TestClient, sql: Sql) -> None:
    response = gift_checkout(customer, {"message": "  \n "})
    assert response.json()["gift"] == {"message": None, "hide_prices": False}
    assert shipments(sql) == [(True, None, False)]


def test_without_gift_the_order_ships_to_me(customer: TestClient, sql: Sql) -> None:
    assert gift_checkout(customer, None).json()["gift"] is None
    assert shipments(sql) == [(False, None, False)]


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("x" * 251, "Keep it to 250 characters."),
        ("\n".join(["line"] * 7), "Keep it to 6 lines."),
        ("Love you ‮dlrow", "Remove the hidden or special characters and try again."),
        ("bell\x07", "Remove the hidden or special characters and try again."),
    ],
    ids=["too-long", "too-many-lines", "bidi-override", "control-character"],
)
def test_a_message_we_wont_keep_is_refused_with_the_reason(
    customer: TestClient, sql: Sql, message: str, reason: str
) -> None:
    response = gift_checkout(customer, {"message": message})

    assert response.status_code == 422
    assert response.json()["error"]["fields"] == [{"field": "gift.message", "message": reason}]
    assert sql("SELECT count(*) FROM orders") == [(0,)]


def test_only_a_gift_has_gift_fields(customer: TestClient, sql: Sql) -> None:
    order_id = gift_checkout(customer, None).json()["id"]
    with pytest.raises(Exception, match="shipments_gift_fields_only_on_gifts"):
        sql("UPDATE shipments SET gift_message = 'hi' WHERE order_id = :id", {"id": order_id})
    with pytest.raises(Exception, match="shipments_gift_fields_only_on_gifts"):
        sql("UPDATE shipments SET hide_prices = true WHERE order_id = :id", {"id": order_id})
    with pytest.raises(Exception, match="shipments_gift_message_length"):
        sql(
            "UPDATE shipments SET is_gift = true, gift_message = '' WHERE order_id = :id",
            {"id": order_id},
        )


def test_the_confirmation_email_says_it_is_a_gift(
    customer: TestClient, db_settings: Settings
) -> None:
    order = gift_checkout(
        customer, {"message": "<b>Open me</b> first\nLove, A.", "hide_prices": True}
    ).json()
    assert pay(customer, order["id"]).json()["status"] == "paid"

    mailer = FakeMailer()
    send_emails(db_settings, mailer)
    [message] = mailer.sent
    text, html = body(message, "plain"), body(message, "html")
    assert "A gift for:\nSam Rivera" in text
    assert "Your message:\n  <b>Open me</b> first\n  Love, A." in text
    assert "Prices are left off the packing slip." in text
    assert "&lt;b&gt;Open me&lt;/b&gt; first<br>Love, A." in html  # text, not markup
    assert "<b>Open me" not in html
    assert "Shipping to" not in text
