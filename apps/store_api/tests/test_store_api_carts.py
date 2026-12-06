"""Database invariants of carts and cart_items, against real Postgres.

The cart API (S2) relies on these constraints for correctness under concurrency, so they are
tested directly with SQL: a buggy or racing request must fail its insert, not create bad state.
"""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import Sql

from store_api.settings import Settings

pytestmark = pytest.mark.integration

USER = uuid.UUID("00000000-0000-0000-0000-00000000000a")
PRODUCT = uuid.UUID("00000000-0000-0000-0000-0000000000b1")
T = datetime(2026, 1, 1, tzinfo=UTC)  # fixed: these tests are about constraints, not time


@pytest.fixture
def db(clean_state: Settings, sql: Sql) -> Sql:
    """A clean database with one user and one product to hang carts on."""
    sql(
        "INSERT INTO users (id, email, password_hash) VALUES (:id, 'u@example.com', 'x')",
        {"id": USER},
    )
    sql(
        "INSERT INTO products (id, slug, title, description, category, price_cents,"
        " fulfillment, image) VALUES (:id, 'lamp', 'Lamp', 'A lamp', 'distance-lamps', 4000,"
        " 'ship', '/lamp.svg')",
        {"id": PRODUCT},
    )
    return sql


def new_cart(
    sql: Sql, *, user: uuid.UUID | None = None, guest: str | None = None, status: str = "open"
) -> uuid.UUID:
    rows = sql(
        "INSERT INTO carts (user_id, guest_token_hash, status, created_at, updated_at)"
        " VALUES (:user, :guest, :status, :t, :t) RETURNING id",
        {"user": user, "guest": guest, "status": status, "t": T},
    )
    cart_id: uuid.UUID = rows[0][0]
    return cart_id


def add_item(
    sql: Sql, cart: uuid.UUID, personalization: dict[str, Any] | None = None, quantity: int = 1
) -> None:
    """Add a line the way the cart API will: an identical line bumps the existing quantity."""
    sql(
        "INSERT INTO cart_items (cart_id, product_id, quantity, personalization, added_at)"
        " VALUES (:cart, :product, :quantity, CAST(:personalization AS jsonb), :t)"
        " ON CONFLICT ON CONSTRAINT cart_items_one_line_per_variant"
        " DO UPDATE SET quantity = cart_items.quantity + excluded.quantity",
        {
            "cart": cart,
            "product": PRODUCT,
            "quantity": quantity,
            "personalization": None if personalization is None else json.dumps(personalization),
            "t": T,
        },
    )


def test_a_cart_has_exactly_one_owner(db: Sql) -> None:
    with pytest.raises(Exception, match="carts_one_owner"):
        new_cart(db)  # neither
    with pytest.raises(Exception, match="carts_one_owner"):
        new_cart(db, user=USER, guest="guesthash")  # both


def test_one_open_cart_per_user_but_closed_carts_are_history(db: Sql) -> None:
    new_cart(db, user=USER, status="checked_out")
    new_cart(db, user=USER, status="checked_out")
    new_cart(db, user=USER)  # closed carts don't count
    with pytest.raises(Exception, match="carts_one_open_per_user"):
        new_cart(db, user=USER)


def test_one_open_cart_per_guest(db: Sql) -> None:
    new_cart(db, guest="guesthash")
    new_cart(db, guest="otherguest")
    with pytest.raises(Exception, match="carts_one_open_per_guest"):
        new_cart(db, guest="guesthash")


def test_cart_status_is_checked(db: Sql) -> None:
    with pytest.raises(Exception, match="carts_status_valid"):
        new_cart(db, user=USER, status="abandoned")  # derived from updated_at, never stored


def test_identical_lines_merge_and_personalized_lines_stay_apart(db: Sql) -> None:
    cart = new_cart(db, user=USER)
    add_item(db, cart)
    add_item(db, cart, quantity=2)  # NULL personalization collides too (NULLS NOT DISTINCT)
    add_item(db, cart, {"engraving": "A+B"})
    add_item(db, cart, {"engraving": "C+D"})

    lines = db(
        "SELECT personalization->>'engraving', quantity FROM cart_items"
        " ORDER BY personalization->>'engraving' NULLS FIRST"
    )
    assert lines == [(None, 3), ("A+B", 1), ("C+D", 1)]


def test_quantity_must_be_positive(db: Sql) -> None:
    cart = new_cart(db, user=USER)
    with pytest.raises(Exception, match="cart_items_quantity_positive"):
        add_item(db, cart, quantity=0)


def test_deleting_a_user_removes_their_carts_but_products_cannot_be_deleted(db: Sql) -> None:
    add_item(db, new_cart(db, user=USER))

    with pytest.raises(Exception, match="cart_items_product_id_fkey"):
        db("DELETE FROM products WHERE id = :id", {"id": PRODUCT})  # deactivate instead

    db("DELETE FROM users WHERE id = :id", {"id": USER})
    assert db("SELECT count(*) FROM carts") == [(0,)]
    assert db("SELECT count(*) FROM cart_items") == [(0,)]
