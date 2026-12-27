"""Changing a cart after checkout cancels its order that isn't paid yet (ADR-0018), so a live
order always matches its cart. FakeProvider and real Postgres.

The bug this closes: check out two items, add a third in another tab, pay the order. Paying
closes the cart, so the third item vanished: not charged, not in the order, not in a cart.
"""

from collections.abc import Callable
from typing import Any

import pytest
from conftest import LAMP, MUG, Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers
from test_store_api_cart_api import add
from test_store_api_cart_merge import login, logout, quantities
from test_store_api_checkout import apply_promo, checkout, customer, save_address
from test_store_api_pay import order_id, pay, provider

from store_api.carts import CART_COOKIE

__all__ = ["customer", "order_id"]  # fixtures, imported so pytest finds them here too
pytestmark = pytest.mark.integration


def line_id(client: TestClient, slug: str) -> str:
    lines = client.get("/api/cart").json()["lines"]
    found: str = next(line["id"] for line in lines if line["product"]["slug"] == slug)
    return found


def add_mug(client: TestClient) -> Any:
    return client.post(
        "/api/cart/items",
        json={"product_id": str(MUG), "quantity": 1},
        headers=csrf_headers(client),
    )


def more_mugs(client: TestClient) -> Any:
    return client.patch(
        f"/api/cart/items/{line_id(client, 'mug')}",
        json={"quantity": 3},
        headers=csrf_headers(client),
    )


def no_lamp(client: TestClient) -> Any:
    item = line_id(client, "lamp")
    return client.delete(f"/api/cart/items/{item}", headers=csrf_headers(client))


def other_promo(client: TestClient) -> Any:
    return client.put("/api/cart/promo", json={"code": "BIG25"}, headers=csrf_headers(client))


def no_promo(client: TestClient) -> Any:
    return client.delete("/api/cart/promo", headers=csrf_headers(client))


EDITS: list[Callable[[TestClient], Any]] = [add_mug, more_mugs, no_lamp, other_promo, no_promo]


def address(sql: Sql) -> str:
    [(address_id,)] = sql("SELECT id::text FROM addresses")
    return str(address_id)


def test_a_line_added_after_checkout_is_paid_for_not_lost(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    add_mug(customer)  # another tab, after "Place order" created the order

    stale = pay(customer, order_id)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "order_canceled"

    order = checkout(customer, address(sql)).json()  # the page shows the new total
    assert pay(customer, order["id"]).json()["status"] == "paid"
    assert sorted((i["title"], i["quantity"]) for i in order["items"]) == [("lamp", 1), ("mug", 3)]
    assert sql("SELECT status FROM orders ORDER BY created_at") == [("canceled",), ("paid",)]


@pytest.mark.parametrize("edit", EDITS, ids=lambda edit: edit.__name__)
def test_every_change_cancels_the_unpaid_order_and_gives_back_its_promo_use(
    customer: TestClient, order_id: str, sql: Sql, edit: Callable[[TestClient], Any]
) -> None:
    assert sql("SELECT used FROM promo_codes") == [(1,)]  # reserved by the checkout

    response = edit(customer)

    assert response.status_code == 200, response.text
    assert sql("SELECT status FROM orders") == [("canceled",)]
    assert sql("SELECT used FROM promo_codes") == [(0,)]
    assert sql("SELECT status FROM carts") == [("open",)]


def test_a_change_that_changes_nothing_keeps_the_order(customer: TestClient, sql: Sql) -> None:
    order = checkout(customer, save_address(customer)).json()  # no promo on this cart
    missing = "00000000-0000-4000-8000-000000000000"

    gone = customer.delete(f"/api/cart/items/{missing}", headers=csrf_headers(customer))
    assert gone.is_success
    assert no_promo(customer).is_success
    assert sql("SELECT status FROM orders") == [("pending_payment",)]
    assert pay(customer, order["id"]).json()["status"] == "paid"


def test_a_change_after_a_lost_answer_finds_the_order_paid(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    pay(customer, order_id, "fake_lost_answer")  # charged; the answer never arrived

    refused = add_mug(customer)

    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "order_paid"
    assert sql("SELECT status FROM orders") == [("paid",)]
    assert sql("SELECT status FROM carts") == [("checked_out",)]
    assert provider(customer).confirm_calls == 1
    assert add_mug(customer).json()["item_count"] == 1  # the next add starts a fresh cart


def test_a_change_during_3d_secure_cancels_that_attempt(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    pay(customer, order_id, "fake_3ds")

    assert add_mug(customer).status_code == 200

    assert sql("SELECT o.status, p.status FROM orders o JOIN payments p ON p.order_id = o.id") == [
        ("canceled", "canceled")
    ]


def test_an_order_in_review_keeps_its_cart_unchanged(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    sql("UPDATE orders SET status = 'in_review'")  # S6: authorized, waiting for a person
    before = quantities(customer)

    refused = add_mug(customer)

    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "order_in_progress"
    assert quantities(customer) == before


def test_the_provider_down_refuses_the_change_and_keeps_everything(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    pay(customer, order_id, "fake_unavailable")  # a payment exists, its outcome unknown to us
    provider(customer).down = True
    before = quantities(customer)

    refused = add_mug(customer)

    assert refused.status_code == 503
    assert quantities(customer) == before
    assert sql("SELECT status FROM orders") == [("pending_payment",)]


def test_a_guest_cart_waits_while_the_account_cart_is_being_paid_for(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    logout(customer)
    add(customer, LAMP)  # a visitor's cart on the same browser (no session, so no CSRF token)

    assert login(customer) == 200

    assert quantities(customer) == {"lamp": 1, "mug": 2}  # the account cart, as checked out
    assert sql("SELECT status FROM orders") == [("pending_payment",)]
    assert CART_COOKIE in customer.cookies  # kept: the guest cart merges at a later login
    assert sorted(sql("SELECT status FROM carts")) == [("open",), ("open",)]

    sql("UPDATE orders SET status = 'declined'")  # that attempt ends
    logout(customer)
    assert login(customer) == 200
    assert quantities(customer) == {"lamp": 2, "mug": 2}


def test_checkout_still_reserves_the_promo_again_after_an_edit(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    add_mug(customer)
    apply_promo(customer)
    assert checkout(customer, address(sql)).status_code == 201
    assert sql("SELECT used FROM promo_codes") == [(1,)]
