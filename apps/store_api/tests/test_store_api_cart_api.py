"""Cart endpoints against real Postgres: visitors and logged-in users, lines, limits."""

import uuid
from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers, signup

from store_api.cart_api import CART_COOKIE, MAX_LINE_QUANTITY
from store_api.hashing import sha256_hex

pytestmark = pytest.mark.integration

LAMP = uuid.UUID("00000000-0000-0000-0000-0000000000b1")
MUG = uuid.UUID("00000000-0000-0000-0000-0000000000b2")


@pytest.fixture
def shop(client: TestClient, sql: Sql) -> TestClient:
    """A client on clean state with two products: a $40 lamp and a $15 mug."""
    for product_id, slug, price in [(LAMP, "lamp", 4000), (MUG, "mug", 1500)]:
        sql(
            "INSERT INTO products (id, slug, title, description, category, price_cents,"
            " fulfillment, image) VALUES (:id, :slug, :slug, 'x', 'distance-lamps', :price,"
            " 'ship', '/x.svg')",
            {"id": product_id, "slug": slug, "price": price},
        )
    return client


def add(
    client: TestClient,
    product: uuid.UUID,
    quantity: int = 1,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = client.post(
        "/api/cart/items",
        json={"product_id": str(product), "quantity": quantity},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_a_visitor_without_a_cart_gets_an_empty_one_and_nothing_is_stored(
    shop: TestClient, sql: Sql
) -> None:
    response = shop.get("/api/cart")
    assert response.json() == {"lines": [], "item_count": 0, "subtotal_cents": 0}
    assert CART_COOKIE not in response.cookies
    assert sql("SELECT count(*) FROM carts") == [(0,)]


def test_a_visitors_first_add_creates_a_guest_cart_behind_a_hashed_cookie(
    shop: TestClient, sql: Sql
) -> None:
    cart = add(shop, LAMP)
    token = shop.cookies[CART_COOKIE]

    assert sql("SELECT user_id, guest_token_hash, status FROM carts") == [
        (None, sha256_hex(token), "open")
    ]
    assert [(line["product"]["slug"], line["quantity"]) for line in cart["lines"]] == [("lamp", 1)]
    assert shop.get("/api/cart").json() == cart  # the cookie finds it again


def test_adding_the_same_product_again_raises_the_quantity(shop: TestClient, sql: Sql) -> None:
    add(shop, LAMP)
    add(shop, MUG, 2)
    cart = add(shop, LAMP, 2)

    assert [(line["product"]["slug"], line["quantity"]) for line in cart["lines"]] == [
        ("lamp", 3),
        ("mug", 2),
    ]
    assert cart["item_count"] == 5
    assert cart["subtotal_cents"] == 3 * 4000 + 2 * 1500
    assert sql("SELECT count(*) FROM carts") == [(1,)]


def test_a_line_cannot_go_past_the_quantity_limit(shop: TestClient) -> None:
    add(shop, LAMP, MAX_LINE_QUANTITY - 1)
    response = shop.post("/api/cart/items", json={"product_id": str(LAMP), "quantity": 2})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "quantity_limit"
    assert shop.get("/api/cart").json()["item_count"] == MAX_LINE_QUANTITY - 1  # unchanged

    too_many = {"product_id": str(MUG), "quantity": MAX_LINE_QUANTITY + 1}
    assert shop.post("/api/cart/items", json=too_many).status_code == 422


def test_unknown_and_inactive_products_cannot_be_added(shop: TestClient, sql: Sql) -> None:
    sql("UPDATE products SET active = false WHERE id = :id", {"id": MUG})
    for product in (uuid.uuid4(), MUG):
        response = shop.post("/api/cart/items", json={"product_id": str(product)})
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "product_not_found"
    assert sql("SELECT count(*) FROM carts") == [(0,)]  # a failed first add leaves no cart


def test_a_deactivated_product_stays_visible_but_stops_counting(shop: TestClient, sql: Sql) -> None:
    add(shop, LAMP)
    add(shop, MUG, 2)
    sql("UPDATE products SET active = false WHERE id = :id", {"id": MUG})

    cart = shop.get("/api/cart").json()
    assert [(line["product"]["slug"], line["available"]) for line in cart["lines"]] == [
        ("lamp", True),
        ("mug", False),
    ]
    assert (cart["item_count"], cart["subtotal_cents"]) == (1, 4000)


def test_visitors_have_separate_carts(shop: TestClient, sql: Sql) -> None:
    add(shop, LAMP)
    first = shop.cookies[CART_COOKIE]
    shop.cookies.clear()  # another browser

    assert shop.get("/api/cart").json()["lines"] == []
    add(shop, MUG)
    assert shop.cookies[CART_COOKIE] != first
    assert sql("SELECT count(*) FROM carts WHERE status = 'open'") == [(2,)]


def test_a_tampered_cart_cookie_is_replaced_not_trusted(shop: TestClient, sql: Sql) -> None:
    shop.cookies.set(CART_COOKIE, "not-a-token")
    assert shop.get("/api/cart").json()["lines"] == []
    response = shop.post("/api/cart/items", json={"product_id": str(LAMP)})
    token = response.cookies[CART_COOKIE]  # the jar holds both now; the response has the new one
    assert token != "not-a-token"
    assert sql("SELECT guest_token_hash FROM carts") == [(sha256_hex(token),)]


def test_a_logged_in_users_cart_belongs_to_the_account(shop: TestClient, sql: Sql) -> None:
    signup(shop)
    add(shop, LAMP, headers=csrf_headers(shop))

    assert CART_COOKIE not in shop.cookies  # no guest cookie for a logged-in user
    assert sql(
        "SELECT c.guest_token_hash, u.email FROM carts c JOIN users u ON u.id = c.user_id"
    ) == [(None, "alex@example.com")]
    assert shop.get("/api/cart").json()["item_count"] == 1


def test_a_logged_in_add_needs_the_csrf_token(shop: TestClient, sql: Sql) -> None:
    signup(shop)
    response = shop.post("/api/cart/items", json={"product_id": str(LAMP)})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert sql("SELECT count(*) FROM carts") == [(0,)]


def test_a_cross_site_add_is_refused_even_for_a_visitor(shop: TestClient, sql: Sql) -> None:
    response = shop.post(
        "/api/cart/items",
        json={"product_id": str(LAMP)},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 403
    assert sql("SELECT count(*) FROM carts") == [(0,)]
