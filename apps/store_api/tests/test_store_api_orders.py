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
        " card_amount_cents, currency, status, device_id, created_at, pay_by)"
        " VALUES (:user, :cart, 4000, 800, 4800, 4800, 'USD', :status, :device, :t, :t)"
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


PRODUCT = uuid.UUID("00000000-0000-0000-0000-0000000000b1")


def new_shipment(sql: Sql, order: uuid.UUID, country: str = "PH") -> uuid.UUID:
    rows = sql(
        "INSERT INTO shipments (order_id, recipient_name, line1, city, postal_code, country,"
        " address_hash, shipping_cents, created_at)"
        " VALUES (:order, 'Sam', '12 Rose St', 'Quezon City', '1100', :country, 'h', 2200, :t)"
        " RETURNING id",
        {"order": order, "country": country, "t": T},
    )
    shipment_id: uuid.UUID = rows[0][0]
    return shipment_id


def add_item(
    sql: Sql, order: uuid.UUID, shipment: uuid.UUID | None, quantity: int = 1, price: int = 4000
) -> None:
    sql(
        "INSERT INTO order_items (order_id, product_id, shipment_id, quantity, unit_price_cents)"
        " VALUES (:order, :product, :shipment, :quantity, :price)",
        {
            "order": order,
            "product": PRODUCT,
            "shipment": shipment,
            "quantity": quantity,
            "price": price,
        },
    )


@pytest.fixture
def order(db: Sql) -> uuid.UUID:
    db(
        "INSERT INTO products (id, slug, title, description, category, price_cents, fulfillment,"
        " image) VALUES (:id, 'lamp', 'Lamp', 'x', 'distance-lamps', 4000, 'ship', '/x.svg')",
        {"id": PRODUCT},
    )
    return new_order(db, new_cart(db))


def test_an_item_ships_in_a_shipment_of_its_own_order(db: Sql, order: uuid.UUID) -> None:
    add_item(db, order, new_shipment(db, order))
    other_order = new_order(db, new_cart(db))
    theirs = new_shipment(db, other_order)
    with pytest.raises(Exception, match="order_items_shipment_same_order_fkey"):
        add_item(db, order, theirs)  # a checkout bug can't put this item in another's box


def test_an_item_without_a_shipment_is_allowed_for_e_gift_cards(db: Sql, order: uuid.UUID) -> None:
    add_item(db, order, None)


def test_the_price_paid_survives_a_price_change(db: Sql, order: uuid.UUID) -> None:
    add_item(db, order, new_shipment(db, order), price=4000)
    db("UPDATE products SET price_cents = 9900")
    assert db("SELECT unit_price_cents FROM order_items") == [(4000,)]


@pytest.mark.parametrize(
    ("quantity", "price", "constraint"),
    [(0, 4000, "order_items_quantity_positive"), (1, -1, "order_items_unit_price_non_negative")],
)
def test_items_have_a_quantity_and_a_price(
    db: Sql, order: uuid.UUID, quantity: int, price: int, constraint: str
) -> None:
    with pytest.raises(Exception, match=constraint):
        add_item(db, order, None, quantity, price)


def test_shipments_go_only_to_supported_countries(db: Sql, order: uuid.UUID) -> None:
    with pytest.raises(Exception, match="shipments_country_supported"):
        new_shipment(db, order, "ZZ")


def test_a_product_that_was_ordered_cannot_be_deleted(db: Sql, order: uuid.UUID) -> None:
    add_item(db, order, None)
    with pytest.raises(Exception, match="order_items_product_id_fkey"):
        db("DELETE FROM products")


def add_payment(sql: Sql, order: uuid.UUID, provider_id: str, amount: int = 4800) -> None:
    sql(
        "INSERT INTO payments (order_id, provider, provider_payment_id, status, amount_cents,"
        " currency, card_brand, created_at)"
        " VALUES (:order, 'fake', :pid, 'succeeded', :amount, 'USD', 'visa', :t)",
        {"order": order, "pid": provider_id, "amount": amount, "t": T},
    )


def test_an_order_is_charged_at_most_once(db: Sql, order: uuid.UUID) -> None:
    add_payment(db, order, "pi_1")
    with pytest.raises(Exception, match="payments_order_id_key"):
        add_payment(db, order, "pi_2")


def test_a_provider_payment_belongs_to_one_order(db: Sql, order: uuid.UUID) -> None:
    add_payment(db, order, "pi_1")
    with pytest.raises(Exception, match="payments_provider_payment_id_key"):
        add_payment(db, new_order(db, new_cart(db)), "pi_1")


def test_a_payment_is_for_a_positive_amount(db: Sql, order: uuid.UUID) -> None:
    with pytest.raises(Exception, match="payments_amount_positive"):
        add_payment(db, order, "pi_1", amount=0)


def test_an_order_with_a_payment_cannot_be_deleted(db: Sql, order: uuid.UUID) -> None:
    add_payment(db, order, "pi_1")
    with pytest.raises(Exception, match="payments_order_id_fkey"):
        db("DELETE FROM orders")
