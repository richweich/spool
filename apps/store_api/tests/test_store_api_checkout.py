"""`POST /api/cart/checkout`: the cart becomes an order waiting for payment (real Postgres)."""

from typing import Any

import pytest
from conftest import LAMP, MUG, Sql
from fastapi.testclient import TestClient
from test_store_api_addresses import ROSE_ST
from test_store_api_auth import csrf_headers, signup
from test_store_api_cart_api import add

pytestmark = pytest.mark.integration


@pytest.fixture
def customer(shop: TestClient, sql: Sql) -> TestClient:
    """Signed up, with a $40 lamp and two $15 mugs in the cart and a promo code in the shop."""
    sql("INSERT INTO promo_codes (code, percent_off, max_uses, used) VALUES ('BIG25', 25, 5, 0)")
    signup(shop)
    add(shop, LAMP, headers=csrf_headers(shop))
    add(shop, MUG, 2, headers=csrf_headers(shop))
    return shop


def save_address(client: TestClient, address: dict[str, Any] = ROSE_ST) -> str:
    response = client.post("/api/addresses", json=address, headers=csrf_headers(client))
    assert response.status_code == 201, response.text
    address_id: str = response.json()["id"]
    return address_id


def apply_promo(client: TestClient, code: str = "BIG25") -> None:
    response = client.put("/api/cart/promo", json={"code": code}, headers=csrf_headers(client))
    assert response.status_code == 200, response.text


def checkout(client: TestClient, address_id: str, expected_total: int | None = None) -> Any:
    if expected_total is None:  # what the customer was shown
        quote = client.post(
            "/api/cart/quote", json={"address_id": address_id}, headers=csrf_headers(client)
        )
        expected_total = quote.json()["total_cents"]
    return client.post(
        "/api/cart/checkout",
        json={"address_id": address_id, "expected_total_cents": expected_total},
        headers=csrf_headers(client),
    )


def test_checkout_creates_an_order_waiting_for_payment(customer: TestClient, sql: Sql) -> None:
    apply_promo(customer)
    address_id = save_address(customer)

    response = checkout(customer, address_id)

    assert response.status_code == 201, response.text
    order = response.json()
    # $70 of items, 25% off ($17.50), $22 to the Philippines.
    assert {k: order[k] for k in ("status", "subtotal_cents", "discount_cents")} == {
        "status": "pending_payment",
        "subtotal_cents": 7000,
        "discount_cents": 1750,
    }
    assert (order["shipping_cents"], order["total_cents"], order["currency"]) == (2200, 7450, "USD")
    assert [(i["title"], i["quantity"], i["unit_price_cents"]) for i in order["items"]] == [
        ("lamp", 1, 4000),
        ("mug", 2, 1500),
    ]
    assert order["ship_to"] == {"id": address_id, **ROSE_ST}

    # Stored the same way, with the device it came from.
    assert sql(
        "SELECT status, total_cents, card_amount_cents, promo_code, device_id IS NOT NULL"
        " FROM orders"
    ) == [("pending_payment", 7450, 7450, "BIG25", True)]
    assert sql("SELECT sum(quantity * unit_price_cents) FROM order_items") == [(7000,)]
    assert sql("SELECT used FROM promo_codes") == [(1,)]  # the use is reserved


def test_the_cart_stays_open_until_the_order_is_paid(customer: TestClient, sql: Sql) -> None:
    checkout(customer, save_address(customer))
    # A declined customer keeps their basket (ADR-0011).
    assert sql("SELECT status FROM carts") == [("open",)]
    assert customer.get("/api/cart").json()["item_count"] == 3


def test_the_order_keeps_its_own_copy_of_the_address(customer: TestClient, sql: Sql) -> None:
    address_id = save_address(customer)
    checkout(customer, address_id)
    customer.delete(f"/api/addresses/{address_id}", headers=csrf_headers(customer))

    assert sql("SELECT recipient_name, city, country, shipping_cents FROM shipments") == [
        ("Sam Rivera", "Quezon City", "PH", 2200)
    ]
    [(address_hash,)] = sql("SELECT address_hash FROM shipments")
    assert len(address_hash) == 64  # the place's keyed hash, for address-reuse features


def test_checking_out_again_replaces_the_waiting_order(customer: TestClient, sql: Sql) -> None:
    apply_promo(customer)
    manila = save_address(customer)
    boston = save_address(customer, {**ROSE_ST, "city": "Boston", "country": "US"})
    first = checkout(customer, manila).json()

    second = checkout(customer, boston)  # back button, changed the address

    assert second.status_code == 201
    statuses = dict(sql("SELECT id::text, status FROM orders"))
    assert statuses == {first["id"]: "canceled", second.json()["id"]: "pending_payment"}
    assert sql("SELECT used FROM promo_codes") == [(1,)]  # given back, then taken again


def test_an_order_already_being_paid_is_not_replaced(customer: TestClient, sql: Sql) -> None:
    address_id = save_address(customer)
    checkout(customer, address_id)
    sql("UPDATE orders SET status = 'in_review'")

    response = checkout(customer, address_id)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "order_in_progress"
    assert sql("SELECT status FROM orders") == [("in_review",)]


def test_a_total_that_changed_since_the_quote_is_refused(customer: TestClient, sql: Sql) -> None:
    apply_promo(customer)
    address_id = save_address(customer)
    quoted = customer.post(
        "/api/cart/quote", json={"address_id": address_id}, headers=csrf_headers(customer)
    ).json()["total_cents"]
    sql("UPDATE products SET price_cents = 4500 WHERE slug = 'lamp'")

    response = checkout(customer, address_id, expected_total=quoted)

    assert response.status_code == 409
    error = response.json()["error"]
    assert error == {
        "code": "total_changed",
        "message": "Your total is now $78.25. Check it and place your order again.",
    }
    assert sql("SELECT count(*) FROM orders") == [(0,)]
    assert sql("SELECT used FROM promo_codes") == [(0,)]  # nothing reserved either


def test_a_codes_last_use_goes_to_one_customer(customer: TestClient, sql: Sql) -> None:
    sql("UPDATE promo_codes SET max_uses = 1")
    apply_promo(customer)
    address_id = save_address(customer)
    quoted = customer.post(
        "/api/cart/quote", json={"address_id": address_id}, headers=csrf_headers(customer)
    ).json()["total_cents"]
    sql("UPDATE promo_codes SET used = 1")  # someone else's checkout got there first

    response = checkout(customer, address_id, expected_total=quoted)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "total_changed"
    assert sql("SELECT used FROM promo_codes") == [(1,)]


def test_an_empty_cart_cannot_be_checked_out(customer: TestClient, sql: Sql) -> None:
    address_id = save_address(customer)
    sql("UPDATE products SET active = false")  # only unavailable lines left
    response = checkout(customer, address_id, expected_total=0)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "cart_empty"


def test_someone_elses_address_is_not_found(customer: TestClient) -> None:
    response = checkout(customer, "00000000-0000-0000-0000-000000000000", expected_total=0)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "address_not_found"


def test_checkout_needs_a_login_and_a_csrf_token(shop: TestClient) -> None:
    body = {"address_id": "00000000-0000-0000-0000-000000000000", "expected_total_cents": 0}
    assert shop.post("/api/cart/checkout", json=body).status_code == 401
    signup(shop)
    assert shop.post("/api/cart/checkout", json=body).status_code == 403
