"""Engraving (S3): typed on the product page, part of the cart line, copied into the order.
Real Postgres. What can be engraved is unit-tested in test_store_api_unit.py."""

import uuid
from typing import Any

import pytest
from conftest import MUG, Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers, signup
from test_store_api_cart_merge import login
from test_store_api_checkout import checkout, save_address
from test_store_api_emails import FakeMailer, body, send_emails
from test_store_api_pay import pay

from store_api.settings import Settings

pytestmark = pytest.mark.integration

BRACELET = uuid.UUID("00000000-0000-0000-0000-0000000000e1")
BERLIN = "52.52° N, 13.40° E"
MANILA = "14.59° N, 120.98° E"


@pytest.fixture
def jeweler(shop: TestClient, sql: Sql) -> TestClient:
    """The shop (a lamp and a mug), plus a $64 bracelet that can be engraved."""
    sql(
        "INSERT INTO products (id, slug, title, description, category, price_cents, fulfillment,"
        " image, personalization) VALUES (:id, 'bracelet', 'Bracelet', 'x', 'keepsakes', 6400,"
        " 'ship', '/x.svg', 'engraving')",
        {"id": BRACELET},
    )
    return shop


def add(client: TestClient, engraving: str | None, product: uuid.UUID = BRACELET) -> Any:
    signed_in = client.get("/api/auth/session").json()["user"] is not None
    return client.post(
        "/api/cart/items",
        json={"product_id": str(product), "engraving": engraving},
        headers=csrf_headers(client) if signed_in else None,
    )


def lines(client: TestClient) -> list[tuple[str | None, int]]:
    cart = client.get("/api/cart").json()
    return [(line["engraving"], line["quantity"]) for line in cart["lines"]]


def test_each_engraving_is_its_own_line_and_the_same_one_adds_up(jeweler: TestClient) -> None:
    for engraving in [BERLIN, MANILA, f"  {BERLIN.replace(' ', '  ')} ", None, "", "   "]:
        response = add(jeweler, engraving)
        assert response.status_code == 200, response.text
    # Spacing doesn't make another engraving, and blank is the same as none.
    assert lines(jeweler) == [(BERLIN, 2), (MANILA, 1), (None, 3)]


@pytest.mark.parametrize(
    ("engraving", "reason"),
    [
        ("x" * 31, "Keep it to 30 characters."),
        ("A + S 🌙", "We can engrave letters, numbers and punctuation, not emoji or symbols."),
        ("abc‮def", "Remove the hidden or special characters and try again."),
    ],
    ids=["too-long", "emoji", "bidi-override"],
)
def test_what_cant_be_engraved_is_refused_with_the_reason(
    jeweler: TestClient, engraving: str, reason: str
) -> None:
    refused = add(jeweler, engraving)
    assert refused.status_code == 400
    assert refused.json()["error"] == {"code": "engraving_invalid", "message": reason}
    assert lines(jeweler) == []


def test_only_engravable_products_take_one(jeweler: TestClient) -> None:
    refused = add(jeweler, "Us", product=MUG)
    assert refused.json()["error"]["message"] == "This one can't be engraved."
    assert add(jeweler, None, product=MUG).status_code == 200


def test_the_order_and_the_email_keep_each_engraving(
    jeweler: TestClient, sql: Sql, db_settings: Settings
) -> None:
    add(jeweler, BERLIN)  # as a visitor: signing up takes the cart along
    signup(jeweler)
    add(jeweler, 'S & A, "always"')
    add(jeweler, None)

    order = checkout(jeweler, save_address(jeweler)).json()
    assert pay(jeweler, order["id"]).json()["status"] == "paid"

    kept = [BERLIN, 'S & A, "always"', None]
    assert [item["engraving"] for item in order["items"]] == kept
    detail = jeweler.get(f"/api/orders/{order['id']}").json()
    assert {item["engraving"] for item in detail["items"]} == set(kept)
    # NULL, not the JSON value null, when there is nothing to engrave.
    assert sql("SELECT count(*) FROM order_items WHERE personalization IS NULL") == [(1,)]

    mailer = FakeMailer()
    send_emails(db_settings, mailer)
    text, html = body(mailer.sent[0], "plain"), body(mailer.sent[0], "html")
    assert text.count("1 x Bracelet") == 3
    assert f"\nEngraved: {BERLIN}\n" in text
    assert "Engraved: S &amp; A, &quot;always&quot;" in html


def test_logging_in_keeps_engraved_lines_apart(jeweler: TestClient) -> None:
    signup(jeweler)
    add(jeweler, BERLIN)
    jeweler.post("/api/auth/logout", headers=csrf_headers(jeweler))
    add(jeweler, BERLIN)
    add(jeweler, MANILA)

    assert login(jeweler) == 200
    assert sorted(lines(jeweler), key=str) == [(MANILA, 1), (BERLIN, 2)]
