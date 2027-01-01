"""Cart changes write their events to the outbox, against real Postgres."""

import json
from typing import Any

import pytest
from conftest import LAMP, MUG, Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers, signup
from test_store_api_cart_api import add
from test_store_api_cart_merge import login, logout

from payguard.common.schemas import (
    CartItemAddedEvent,
    CartItemRemovedEvent,
    CartMergedEvent,
    parse_store_event,
)
from store_api.carts import MAX_LINE_QUANTITY
from store_api.settings import Settings

pytestmark = pytest.mark.integration


def cart_events(sql: Sql) -> list[Any]:
    rows = sql("SELECT key, value FROM outbox_events ORDER BY id")
    events = [(key, parse_store_event(json.dumps(value))) for key, value in rows]
    return [(key, e) for key, e in events if e.event_type.startswith("cart.")]


def changes(sql: Sql) -> list[tuple[str, str, int]]:
    """(event type, product, quantity) per item event; lamp or mug."""
    names = {str(LAMP): "lamp", str(MUG): "mug"}
    return [
        (e.event_type, names[str(e.payload.product_id)], e.payload.quantity)
        for _, e in cart_events(sql)
        if isinstance(e, CartItemAddedEvent | CartItemRemovedEvent)
    ]


def line_id(client: TestClient, slug: str) -> str:
    lines = client.get("/api/cart").json()["lines"]
    found: str = next(line["id"] for line in lines if line["product"]["slug"] == slug)
    return found


def set_quantity(client: TestClient, slug: str, quantity: int) -> int:
    response = client.patch(
        f"/api/cart/items/{line_id(client, slug)}",
        json={"quantity": quantity},
        headers=csrf_headers(client),
    )
    return response.status_code


def test_a_guests_add_is_published_keyed_by_device(shop: TestClient, sql: Sql) -> None:
    add(shop, LAMP, 2)
    [(cart_id,)] = sql("SELECT id FROM carts")
    [(key, event)] = cart_events(sql)

    assert isinstance(event, CartItemAddedEvent)
    assert (event.payload.cart_id, event.payload.user_id_hash) == (cart_id, None)
    assert (event.payload.category, event.payload.unit_price_cents) == ("distance-lamps", 4000)
    assert (event.payload.quantity, event.payload.personalized) == (2, False)
    assert key == event.payload.actor.device_id_hash


def test_quantity_changes_are_published_as_what_was_added_or_removed(
    shop: TestClient, sql: Sql
) -> None:
    signup(shop)
    add(shop, LAMP, 2, headers=csrf_headers(shop))
    add(shop, LAMP, 1, headers=csrf_headers(shop))  # the same line: 3 now
    add(shop, MUG, headers=csrf_headers(shop))
    assert set_quantity(shop, "lamp", 5) == 200
    assert set_quantity(shop, "lamp", 1) == 200
    assert set_quantity(shop, "lamp", 1) == 200  # no change, no event
    assert set_quantity(shop, "lamp", 0) == 200
    mug = line_id(shop, "mug")
    assert shop.delete(f"/api/cart/items/{mug}", headers=csrf_headers(shop)).status_code == 200
    assert shop.delete(f"/api/cart/items/{mug}", headers=csrf_headers(shop)).status_code == 200

    assert changes(sql) == [
        ("cart.item_added", "lamp", 2),
        ("cart.item_added", "lamp", 1),
        ("cart.item_added", "mug", 1),
        ("cart.item_added", "lamp", 2),
        ("cart.item_removed", "lamp", 4),
        ("cart.item_removed", "lamp", 1),
        ("cart.item_removed", "mug", 1),  # the second delete found nothing to remove
    ]
    [(user_id,)] = sql("SELECT id FROM users")
    keys = {key for key, _ in cart_events(sql)}
    assert len(keys) == 1  # one account: one partition, in order
    assert all(e.payload.user_id_hash is not None for _, e in cart_events(sql))
    assert str(user_id) not in json.dumps(
        [value for (value,) in sql("SELECT value FROM outbox_events")]
    )


def test_a_refused_add_writes_no_event(shop: TestClient, sql: Sql) -> None:
    add(shop, LAMP, MAX_LINE_QUANTITY)
    response = shop.post("/api/cart/items", json={"product_id": str(LAMP), "quantity": 1})
    assert response.status_code == 409
    assert changes(sql) == [("cart.item_added", "lamp", MAX_LINE_QUANTITY)]


def test_signing_up_publishes_the_adopted_cart(
    shop: TestClient, sql: Sql, clean_state: Settings
) -> None:
    add(shop, LAMP, 2)
    add(shop, MUG)
    [(guest_cart,)] = sql("SELECT id FROM carts")
    signup(shop)

    [*_, (key, merged)] = cart_events(sql)
    assert isinstance(merged, CartMergedEvent)
    assert merged.payload.from_cart_id == merged.payload.into_cart_id == guest_cart
    assert merged.payload.item_count == 2
    assert key == merged.payload.user_id_hash


def test_logging_in_publishes_the_merge_into_the_account_cart(shop: TestClient, sql: Sql) -> None:
    signup(shop)
    add(shop, MUG, headers=csrf_headers(shop))
    [(account_cart,)] = sql("SELECT id FROM carts")
    logout(shop)
    add(shop, LAMP, 3)  # as a visitor again
    [(guest_cart,)] = sql("SELECT id FROM carts WHERE user_id IS NULL")

    assert login(shop) == 200

    [*_, (_, merged)] = cart_events(sql)
    assert isinstance(merged, CartMergedEvent)
    assert (merged.payload.from_cart_id, merged.payload.into_cart_id) == (guest_cart, account_cart)
    assert merged.payload.item_count == 1


def test_logging_in_without_a_guest_cart_publishes_no_merge(shop: TestClient, sql: Sql) -> None:
    signup(shop)
    logout(shop)
    assert login(shop) == 200
    assert cart_events(sql) == []
