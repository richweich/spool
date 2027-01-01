"""Promo codes on the cart, against real Postgres: applying, pricing, expiry, limits, merging."""

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import LAMP, MUG, Sql
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from test_store_api_auth import PASSWORD, csrf_headers, signup
from test_store_api_cart_api import add

from store_api.app import create_app
from store_api.carts import discount_cents
from store_api.db import create_sessionmaker
from store_api.seed import seed_promo_codes
from store_api.settings import Settings

pytestmark = pytest.mark.integration

NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)


class FixedClock:
    def now(self) -> datetime:
        return NOW


@pytest.fixture
def store(clean_state: Settings, sql: Sql) -> Any:
    """The shop's two products, the codes below, and an app whose clock reads NOW."""
    for product_id, slug, price in [(LAMP, "lamp", 4000), (MUG, "mug", 1500)]:
        sql(
            "INSERT INTO products (id, slug, title, description, category, price_cents,"
            " fulfillment, image) VALUES (:id, :slug, :slug, 'x', 'distance-lamps', :price,"
            " 'ship', '/x.svg')",
            {"id": product_id, "slug": slug, "price": price},
        )
    sql(
        "INSERT INTO promo_codes (code, percent_off, max_uses, used, valid_from, valid_to) VALUES"
        " ('MILES15', 15, NULL, 0, NULL, NULL),"
        " ('BIG25', 25, NULL, 0, NULL, NULL),"
        " ('USEDUP', 50, 3, 3, NULL, NULL),"
        " ('LAPSED', 50, NULL, 0, '2026-01-01Z', '2026-05-01Z'),"
        " ('SOON', 50, NULL, 0, '2026-07-01Z', NULL)"
    )
    with TestClient(create_app(clean_state, clock=FixedClock())) as client:
        yield client


def apply(client: TestClient, code: str, headers: dict[str, str] | None = None) -> Any:
    return client.put("/api/cart/promo", json={"code": code}, headers=headers)


def test_discount_rounds_down_to_the_cent() -> None:
    assert discount_cents(1999, 15) == 299  # 299.85 -> 299: never more off than promised
    assert discount_cents(4000, 100) == 4000


def test_a_code_takes_percent_off_the_items(store: TestClient) -> None:
    add(store, LAMP)
    add(store, MUG)
    response = apply(store, " miles15 ")  # case and spaces don't matter
    assert response.status_code == 200
    cart = response.json()
    assert cart["promo"] == {"code": "MILES15", "percent_off": 15}
    assert (cart["subtotal_cents"], cart["discount_cents"], cart["items_total_cents"]) == (
        5500,
        825,
        4675,
    )
    assert store.get("/api/cart").json() == cart  # stored on the cart


def test_a_new_code_replaces_the_old_and_can_be_removed(store: TestClient) -> None:
    add(store, LAMP)
    apply(store, "MILES15")
    assert apply(store, "BIG25").json()["discount_cents"] == 1000

    cart = store.delete("/api/cart/promo").json()
    assert (cart["promo"], cart["discount_cents"], cart["items_total_cents"]) == (None, 0, 4000)
    assert store.delete("/api/cart/promo").status_code == 200  # idempotent


@pytest.mark.parametrize("code", ["NOPE", "USEDUP", "LAPSED", "SOON"])
def test_unusable_codes_all_get_the_same_answer(store: TestClient, code: str) -> None:
    add(store, LAMP)
    response = apply(store, code)
    assert response.status_code == 400
    error = response.json()["error"]
    assert error == {"code": "promo_invalid", "message": "That code isn't valid."}
    assert store.get("/api/cart").json()["promo"] is None


def test_a_code_that_lapses_stops_counting(store: TestClient, sql: Sql) -> None:
    add(store, LAMP)
    apply(store, "MILES15")
    sql("UPDATE promo_codes SET valid_to = '2026-05-31Z' WHERE code = 'MILES15'")
    cart = store.get("/api/cart").json()
    assert (cart["promo"], cart["discount_cents"]) == (None, 0)


def test_a_code_needs_a_cart(store: TestClient, sql: Sql) -> None:
    response = apply(store, "MILES15")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "cart_empty"
    assert sql("SELECT count(*) FROM carts") == [(0,)]


def test_guessing_codes_is_rate_limited(store: TestClient) -> None:
    add(store, LAMP)
    for attempt in range(10):
        assert apply(store, f"GUESS{attempt}").status_code == 400
    blocked = apply(store, "MILES15")  # even a right code, once the limit is hit
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


def test_unavailable_lines_get_no_discount(store: TestClient, sql: Sql) -> None:
    add(store, LAMP)
    add(store, MUG)
    apply(store, "BIG25")
    sql("UPDATE products SET active = false WHERE id = :id", {"id": MUG})
    cart = store.get("/api/cart").json()
    assert (cart["subtotal_cents"], cart["discount_cents"]) == (4000, 1000)


def test_a_logged_in_customer_needs_the_csrf_token(store: TestClient) -> None:
    signup(store)
    add(store, LAMP, headers=csrf_headers(store))
    assert apply(store, "MILES15").status_code == 403
    assert apply(store, "MILES15", headers=csrf_headers(store)).status_code == 200


def test_the_guest_code_comes_along_unless_the_account_has_one(store: TestClient) -> None:
    signup(store)
    add(store, MUG, headers=csrf_headers(store))
    store.post("/api/auth/logout", headers=csrf_headers(store))
    add(store, LAMP)
    apply(store, "BIG25")

    login = store.post("/api/auth/login", json={"email": "alex@example.com", "password": PASSWORD})
    assert login.status_code == 200
    assert store.get("/api/cart").json()["promo"] == {"code": "BIG25", "percent_off": 25}

    apply(store, "MILES15", headers=csrf_headers(store))
    store.post("/api/auth/logout", headers=csrf_headers(store))
    add(store, LAMP)
    apply(store, "BIG25")
    store.post("/api/auth/login", json={"email": "alex@example.com", "password": PASSWORD})
    assert store.get("/api/cart").json()["promo"]["code"] == "MILES15"  # the account's wins


def test_reseeding_updates_terms_but_keeps_counted_uses(clean_state: Settings, sql: Sql) -> None:
    async def seed() -> None:
        engine = create_async_engine(clean_state.database_url())
        try:
            async with create_sessionmaker(engine, clean_state)() as db:
                await seed_promo_codes(db)
        finally:
            await engine.dispose()

    asyncio.run(seed())
    sql("UPDATE promo_codes SET used = 7, percent_off = 99 WHERE code = 'MILES15'")
    asyncio.run(seed())
    assert sql("SELECT percent_off, used FROM promo_codes WHERE code = 'MILES15'") == [(15, 7)]
