"""Database invariants of orders and their cart, against real Postgres.

Each checkout attempt is its own order, so a cart collects its failed attempts as history, but at
most one order per cart is live. The checkout and pay endpoints (S2) rely on that index to stop a
cart being charged twice when two requests race, so it is tested directly with SQL.
"""

import uuid
from datetime import UTC, datetime

import pytest
from conftest import Sql

from store_api.settings import Settings

pytestmark = pytest.mark.integration

USER = uuid.UUID("00000000-0000-0000-0000-00000000000a")
DEVICE = "d" * 64
T = datetime(2026, 1, 1, tzinfo=UTC)  # fixed: these tests are about constraints, not time


@pytest.fixture
def db(clean_state: Settings, sql: Sql) -> Sql:
    """A clean database with one user and one device to hang orders on."""
    sql(
        "INSERT INTO users (id, email, password_hash) VALUES (:id, 'u@example.com', 'x')",
        {"id": USER},
    )
    sql(
        "INSERT INTO devices (id, first_seen, last_seen) VALUES (:id, :t, :t)",
        {"id": DEVICE, "t": T},
    )
    return sql


def new_cart(sql: Sql) -> uuid.UUID:
    rows = sql(
        "INSERT INTO carts (guest_token_hash, created_at, updated_at)"
        " VALUES (:guest, :t, :t) RETURNING id",
        {"guest": uuid.uuid4().hex, "t": T},  # guest carts: any number of them may be open
    )
    cart_id: uuid.UUID = rows[0][0]
    return cart_id


def new_order(sql: Sql, cart: uuid.UUID | None, status: str = "pending_payment") -> uuid.UUID:
    rows = sql(
        "INSERT INTO orders (user_id, cart_id, subtotal_cents, shipping_cents, total_cents,"
        " card_amount_cents, currency, status, device_id, created_at)"
        " VALUES (:user, :cart, 4000, 800, 4800, 4800, 'USD', :status, :device, :t)"
        " RETURNING id",
        {"user": USER, "cart": cart, "status": status, "device": DEVICE, "t": T},
    )
    order_id: uuid.UUID = rows[0][0]
    return order_id


def test_an_order_needs_an_existing_cart(db: Sql) -> None:
    with pytest.raises(Exception, match="cart_id"):
        new_order(db, None)
    with pytest.raises(Exception, match="orders_cart_id_fkey"):
        new_order(db, uuid.uuid4())


def test_failed_attempts_stay_as_history_next_to_one_live_order(db: Sql) -> None:
    cart = new_cart(db)
    new_order(db, cart, "declined")
    new_order(db, cart, "declined")
    new_order(db, cart, "canceled")
    new_order(db, cart, "paid")

    assert db("SELECT count(*) FROM orders WHERE cart_id = :cart", {"cart": cart}) == [(4,)]


@pytest.mark.parametrize(
    "live", ["pending_payment", "requires_action", "in_review", "paid", "refunded", "disputed"]
)
def test_a_cart_has_at_most_one_live_order(db: Sql, live: str) -> None:
    cart = new_cart(db)
    new_order(db, cart, live)
    with pytest.raises(Exception, match="orders_one_live_per_cart"):
        new_order(db, cart)  # a second checkout racing the first
    new_order(db, new_cart(db))  # other carts are unaffected


def test_a_failed_attempt_frees_the_cart_for_a_retry(db: Sql) -> None:
    cart = new_cart(db)
    first = new_order(db, cart)
    db("UPDATE orders SET status = 'declined' WHERE id = :id", {"id": first})
    new_order(db, cart)  # the retry


def test_a_declined_order_cannot_come_back_to_life_beside_the_retry(db: Sql) -> None:
    cart = new_cart(db)
    first = new_order(db, cart, "declined")
    new_order(db, cart)
    with pytest.raises(Exception, match="orders_one_live_per_cart"):
        db("UPDATE orders SET status = 'pending_payment' WHERE id = :id", {"id": first})


def test_a_cart_with_orders_cannot_be_deleted(db: Sql) -> None:
    cart = new_cart(db)
    new_order(db, cart, "declined")
    with pytest.raises(Exception, match="orders_cart_id_fkey"):
        db("DELETE FROM carts WHERE id = :id", {"id": cart})
