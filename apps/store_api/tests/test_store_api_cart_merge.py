"""Logging in or signing up takes the visitor's cart along, against real Postgres."""

import pytest
from conftest import LAMP, MUG, Sql
from fastapi.testclient import TestClient
from test_store_api_auth import PASSWORD, csrf_headers, signup
from test_store_api_cart_api import add

from store_api.carts import CART_COOKIE, MAX_LINE_QUANTITY

pytestmark = pytest.mark.integration

EMAIL = "alex@example.com"


def login(client: TestClient, password: str = PASSWORD) -> int:
    return client.post("/api/auth/login", json={"email": EMAIL, "password": password}).status_code


def logout(client: TestClient) -> None:
    assert client.post("/api/auth/logout", headers=csrf_headers(client)).status_code == 204


def quantities(client: TestClient) -> dict[str, int]:
    cart = client.get("/api/cart").json()
    return {line["product"]["slug"]: line["quantity"] for line in cart["lines"]}


def test_signing_up_adopts_the_visitors_cart(shop: TestClient, sql: Sql) -> None:
    add(shop, LAMP, 2)
    [(created_at,)] = sql("SELECT created_at FROM carts")

    signup(shop)

    assert quantities(shop) == {"lamp": 2}
    # The same cart, now owned by the account: its age (a fraud feature) carries over.
    assert sql(
        "SELECT c.status, c.guest_token_hash, c.created_at, u.email"
        " FROM carts c JOIN users u ON u.id = c.user_id"
    ) == [("open", None, created_at, EMAIL)]
    assert CART_COOKIE not in shop.cookies  # the session finds the cart from now on


def test_logging_in_merges_into_the_accounts_cart(shop: TestClient, sql: Sql) -> None:
    signup(shop)
    add(shop, LAMP, headers=csrf_headers(shop))
    add(shop, MUG, headers=csrf_headers(shop))
    logout(shop)
    add(shop, LAMP, 3)  # as a visitor again

    assert login(shop) == 200

    assert quantities(shop) == {"lamp": 4, "mug": 1}
    # The guest cart stays as history, closed, with its own lines untouched.
    assert sql(
        "SELECT c.status, sum(i.quantity) FROM carts c JOIN cart_items i ON i.cart_id = c.id"
        " WHERE c.user_id IS NULL GROUP BY c.status"
    ) == [("merged", 3)]
    assert CART_COOKIE not in shop.cookies


def test_a_merged_line_stops_at_the_quantity_limit(shop: TestClient) -> None:
    signup(shop)
    add(shop, LAMP, MAX_LINE_QUANTITY - 2, headers=csrf_headers(shop))
    logout(shop)
    add(shop, LAMP, 5)

    assert login(shop) == 200
    assert quantities(shop) == {"lamp": MAX_LINE_QUANTITY}


def test_logging_in_without_a_guest_cart_changes_nothing(shop: TestClient, sql: Sql) -> None:
    signup(shop)
    add(shop, MUG, headers=csrf_headers(shop))
    logout(shop)

    assert login(shop) == 200
    assert quantities(shop) == {"mug": 1}
    assert sql("SELECT count(*) FROM carts") == [(1,)]


def test_a_failed_login_leaves_the_guest_cart_alone(shop: TestClient, sql: Sql) -> None:
    signup(shop)
    logout(shop)
    add(shop, LAMP)

    assert login(shop, "wrong password!") == 401

    assert sql("SELECT status, user_id FROM carts") == [("open", None)]
    assert quantities(shop) == {"lamp": 1}  # still the visitor's cart, cookie intact


def test_an_already_merged_cart_is_not_merged_twice(shop: TestClient, sql: Sql) -> None:
    signup(shop)
    add(shop, MUG, headers=csrf_headers(shop))
    logout(shop)
    add(shop, LAMP)
    old_cookie = shop.cookies[CART_COOKIE]
    assert login(shop) == 200
    logout(shop)

    shop.cookies.set(CART_COOKIE, old_cookie)  # a stale cookie, e.g. from a second tab's login
    assert login(shop) == 200

    assert quantities(shop) == {"lamp": 1, "mug": 1}
