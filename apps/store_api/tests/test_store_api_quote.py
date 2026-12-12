"""`POST /api/cart/quote`: the cart's total shipped to a saved address, against real Postgres."""

from typing import Any

import pytest
from conftest import LAMP, MUG, Sql
from fastapi.testclient import TestClient
from test_store_api_addresses import ROSE_ST
from test_store_api_auth import csrf_headers, signup
from test_store_api_cart_api import add

pytestmark = pytest.mark.integration


@pytest.fixture
def customer(shop: TestClient) -> TestClient:
    signup(shop)
    return shop


def save(client: TestClient, address: dict[str, Any]) -> str:
    response = client.post("/api/addresses", json=address, headers=csrf_headers(client))
    assert response.status_code == 201, response.text
    address_id: str = response.json()["id"]
    return address_id


def quote(client: TestClient, address_id: str) -> Any:
    return client.post(
        "/api/cart/quote", json={"address_id": address_id}, headers=csrf_headers(client)
    )


def test_the_quote_adds_shipping_for_the_addresses_country(customer: TestClient) -> None:
    add(customer, LAMP, headers=csrf_headers(customer))
    add(customer, MUG, 2, headers=csrf_headers(customer))
    manila = save(customer, ROSE_ST)
    boston = save(customer, {**ROSE_ST, "city": "Boston", "region": "MA", "country": "US"})

    response = quote(customer, manila)
    assert response.status_code == 200
    body = response.json()
    assert body["cart"] == customer.get("/api/cart").json()
    assert body["ship_to"] == {"id": manila, **ROSE_ST}
    assert (body["shipping_cents"], body["total_cents"]) == (2200, 7000 + 2200)

    # One flat price per shipment, however many items: only the country changes it.
    assert quote(customer, boston).json()["total_cents"] == 7000 + 600


def test_shipping_is_added_after_the_discount(customer: TestClient, sql: Sql) -> None:
    sql("INSERT INTO promo_codes (code, percent_off, used) VALUES ('BIG25', 25, 0)")
    add(customer, LAMP, headers=csrf_headers(customer))
    customer.put("/api/cart/promo", json={"code": "BIG25"}, headers=csrf_headers(customer))
    body = quote(customer, save(customer, ROSE_ST)).json()
    # 25% off the items only, never off shipping.
    assert (body["cart"]["discount_cents"], body["total_cents"]) == (1000, 3000 + 2200)


def test_an_empty_cart_has_no_quote(customer: TestClient, sql: Sql) -> None:
    address = save(customer, ROSE_ST)
    response = quote(customer, address)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "cart_empty"
    assert sql("SELECT count(*) FROM carts") == [(0,)]  # quoting creates nothing

    add(customer, MUG, headers=csrf_headers(customer))
    sql("UPDATE products SET active = false")  # only unavailable lines left
    assert quote(customer, address).status_code == 409


def test_someone_elses_address_is_not_found(customer: TestClient, sql: Sql) -> None:
    add(customer, LAMP, headers=csrf_headers(customer))
    sql("INSERT INTO users (email, password_hash) VALUES ('other@example.com', 'x')")
    sql(
        "INSERT INTO addresses (user_id, name, line1, city, postal_code, country,"
        " normalized_hash, created_at) SELECT id, 'O', 'L', 'C', 'P', 'US', 'h', now()"
        " FROM users WHERE email = 'other@example.com'"
    )
    [(theirs,)] = sql("SELECT id FROM addresses")

    response = quote(customer, str(theirs))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "address_not_found"
    assert quote(customer, "00000000-0000-0000-0000-000000000000").status_code == 404


def test_a_quote_needs_a_login_and_a_csrf_token(shop: TestClient) -> None:
    add(shop, LAMP)
    body = {"address_id": "00000000-0000-0000-0000-000000000000"}
    assert shop.post("/api/cart/quote", json=body).status_code == 401
    signup(shop)
    assert shop.post("/api/cart/quote", json=body).status_code == 403
