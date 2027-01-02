"""SQLAlchemy models for the store database. Migrations in store_api/migrations must match them
(an integration test compares the two)."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    String,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from store_api.catalog import CATEGORY_SLUGS
from store_api.shipping import COUNTRY_CODES


class Base(DeclarativeBase):
    # Every datetime column is TIMESTAMPTZ: instants, never local wall-clock times.
    type_annotation_map = {datetime: DateTime(timezone=True)}


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('customer', 'admin')", name="users_role_valid"),
        CheckConstraint("status IN ('active', 'disabled')", name="users_status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # Stored lower-cased (see auth.normalize_email), so the unique index is case-insensitive.
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str]
    role: Mapped[str] = mapped_column(server_default="customer")
    status: Mapped[str] = mapped_column(server_default="active")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Session(Base):
    """A logged-in browser (ADR-0002). The cookie holds a random token; only its SHA-256 lives
    here, so a database leak yields no usable sessions. Deleting the row logs the user out."""

    __tablename__ = "sessions"
    __table_args__ = (Index("sessions_user_id_idx", "user_id"),)

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"))
    ip: Mapped[str | None] = mapped_column(INET)  # None when the address wasn't a valid IP
    # Synchronizer token (ADR-0004). Stored as-is: useless without the session cookie itself.
    csrf_token: Mapped[str] = mapped_column(String(43))


class Device(Base):
    """A browser, recognized by its device-ID cookie (see devices.py). `id` is the cookie's
    SHA-256. Written only on meaningful actions (signup, login, orders), not on every visit."""

    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_seen: Mapped[datetime]
    last_seen: Mapped[datetime]
    user_agent: Mapped[str | None] = mapped_column(String(512))


LOGIN_FAILURE_REASONS = ("unknown_email", "wrong_password", "account_disabled", "email_taken")


class LoginEvent(Base):
    """One row per signup or login attempt, successful or not: account-takeover and
    credential-stuffing signals. Append-only. Requests refused by a rate limit aren't recorded:
    the limit exists to make blocked attempts cheap, and a write per attempt would undo that.

    failure_reason is internal and finer than the API's answer, which is always the same 401
    (no enumeration). email_hmac is a keyed hash of the normalized email, so "one device tries
    many accounts" is countable even for emails with no account, without storing the email."""

    __tablename__ = "login_events"
    __table_args__ = (
        CheckConstraint("kind IN ('signup', 'login')", name="login_events_kind_valid"),
        CheckConstraint(
            "failure_reason IN ("
            + ", ".join(f"'{reason}'" for reason in LOGIN_FAILURE_REASONS)
            + ")",
            name="login_events_failure_reason_valid",
        ),
        CheckConstraint(
            "success = (failure_reason IS NULL)", name="login_events_success_has_no_reason"
        ),
        Index("login_events_user_id_event_time_idx", "user_id", "event_time"),
        Index("login_events_device_id_event_time_idx", "device_id", "event_time"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # From the Clock (ADR-0006), not the database: sim time when the simulator drives the store.
    event_time: Mapped[datetime]
    kind: Mapped[str]
    success: Mapped[bool]
    failure_reason: Mapped[str | None]
    # The account involved, when one exists. SET NULL keeps the security history if an account
    # is deleted; email_hmac still ties its rows together.
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    email_hmac: Mapped[str] = mapped_column(String(64))
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"))
    ip: Mapped[str | None] = mapped_column(INET)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


ORDER_STATUSES = (
    "pending_payment",
    "requires_action",
    "in_review",
    "paid",
    "declined",
    "canceled",
    "partially_refunded",
    "refunded",
    "disputed",
)
# Failed checkout attempts. They stay on the cart as history (card testing shows up as many of
# them); every other status is "live" and counts toward the one-live-order-per-cart index.
ORDER_FAILED_STATUSES = ("declined", "canceled")
# Still waiting for the customer: checkout may replace them, and the worker ends them after
# `pay_by`. An order further along (in review, paid) can't be.
ORDER_UNPAID_STATUSES = ("pending_payment", "requires_action")


class Order(Base):
    """A checkout: what was charged and how it was paid. Items and shipments hang off it (S2, S3).

    The money columns are integer cents (Stripe's unit; no float or decimal handling anywhere),
    and the CHECKs make the arithmetic an invariant: a buggy checkout fails its insert instead of
    charging a wrong amount. The CHECK on status lists the allowed values; which transitions are
    legal is the order state machine's job (S2).

    Each checkout attempt is its own order, so a cart can have many. At most one of them is live
    (not declined or canceled): a partial unique index, so two racing checkouts can't both reach
    the payment step and charge the same cart twice.
    """

    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(
            "subtotal_cents >= 0 AND shipping_cents >= 0 AND discount_cents >= 0"
            " AND gift_card_cents >= 0 AND total_cents >= 0 AND card_amount_cents >= 0",
            name="orders_amounts_non_negative",
        ),
        CheckConstraint(
            "total_cents = subtotal_cents + shipping_cents - discount_cents",
            name="orders_total_adds_up",
        ),
        CheckConstraint(
            "gift_card_cents + card_amount_cents = total_cents", name="orders_total_is_paid"
        ),
        # Promo codes are percent off the items (promo_codes.percent_off), never shipping.
        CheckConstraint("discount_cents <= subtotal_cents", name="orders_discount_within_subtotal"),
        CheckConstraint(_in("status", ORDER_STATUSES), name="orders_status_valid"),
        Index("orders_user_id_created_at_idx", "user_id", "created_at"),
        Index("orders_cart_id_idx", "cart_id"),
        Index(
            "orders_one_live_per_cart",
            "cart_id",
            unique=True,
            postgresql_where=text("NOT " + _in("status", ORDER_FAILED_STATUSES)),
        ),
        Index(  # the worker's queue of abandoned orders
            "orders_unpaid_pay_by_idx",
            "pay_by",
            postgresql_where=text(_in("status", ORDER_UNPAID_STATUSES)),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # RESTRICT: orders are financial records. Erasing a customer means anonymizing the user row
    # (status disabled, email scrubbed), not deleting it.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    # RESTRICT for the same reason: the cart is the order's history (cart age, guest or not).
    cart_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("carts.id", ondelete="RESTRICT"))
    subtotal_cents: Mapped[int]
    shipping_cents: Mapped[int]
    discount_cents: Mapped[int] = mapped_column(server_default="0")
    gift_card_cents: Mapped[int] = mapped_column(server_default="0")
    total_cents: Mapped[int]
    card_amount_cents: Mapped[int]
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(server_default="pending_payment")
    is_gift: Mapped[bool] = mapped_column(server_default=false())
    promo_code: Mapped[str | None]
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"))
    ip: Mapped[str | None] = mapped_column(INET)
    # From the Clock (ADR-0006), so no server default: forgetting it fails the insert.
    created_at: Mapped[datetime]
    # If it isn't paid by then, the worker ends it (abandoned.py). Means nothing once it is.
    pay_by: Mapped[datetime]


class Product(Base):
    """A catalog product (seeded from catalog.py by store-api-seed, upserted by slug). Never
    deleted: inactive products disappear from the catalog but order items keep pointing at them.
    """

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint(_in("category", CATEGORY_SLUGS), name="products_category_valid"),
        CheckConstraint(
            _in("personalization", ("none", "engraving", "voice")),
            name="products_personalization_valid",
        ),
        CheckConstraint(
            _in("fulfillment", ("ship", "flowers", "digital")), name="products_fulfillment_valid"
        ),
        CheckConstraint("price_cents > 0", name="products_price_positive"),
        Index("products_category_idx", "category", postgresql_where=text("active")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str]
    category: Mapped[str] = mapped_column(String(32))
    price_cents: Mapped[int]
    is_pair: Mapped[bool] = mapped_column(server_default=false())
    personalization: Mapped[str] = mapped_column(server_default="none")
    fulfillment: Mapped[str]
    image: Mapped[str] = mapped_column(String(300))
    active: Mapped[bool] = mapped_column(server_default=true())
    # Operational bookkeeping, not event data: the database clock is fine here (ADR-0006).
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


CART_STATUSES = ("open", "checked_out", "merged")


class Address(Base):
    """A saved shipping address. `normalized_hash` identifies the place, not the person: a keyed
    HMAC of the address without the recipient's name, so "many accounts ship here" counts a
    reshipping hub even when every order uses a different name. Never edited: a change is a new
    address, so created_at stays honest ("address added in the last day" is a fraud signal)."""

    __tablename__ = "addresses"
    __table_args__ = (
        CheckConstraint(_in("country", COUNTRY_CODES), name="addresses_country_supported"),
        Index("addresses_user_id_created_at_idx", "user_id", "created_at"),
        Index("addresses_normalized_hash_idx", "normalized_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # CASCADE: an address is personal data and means nothing without its user. Orders keep their
    # own snapshot of where they shipped (S3 shipments).
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    line1: Mapped[str] = mapped_column(String(200))
    line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100))
    region: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str] = mapped_column(String(20))
    country: Mapped[str] = mapped_column(String(2))
    normalized_hash: Mapped[str] = mapped_column(String(64))
    # From the Clock (ADR-0006): address age is a fraud feature.
    created_at: Mapped[datetime]


class PromoCode(Base):
    """A percent-off code for the items in a cart (never shipping). Codes are stored upper-case
    and matched case-insensitively. `used` counts paid orders; checkout reserves a use (S2)."""

    __tablename__ = "promo_codes"
    __table_args__ = (
        CheckConstraint("code = upper(code)", name="promo_codes_code_uppercase"),
        CheckConstraint("percent_off BETWEEN 1 AND 100", name="promo_codes_percent_off_range"),
        CheckConstraint("max_uses IS NULL OR max_uses > 0", name="promo_codes_max_uses_positive"),
        CheckConstraint(
            "used >= 0 AND (max_uses IS NULL OR used <= max_uses)",
            name="promo_codes_used_within_max",
        ),
        CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from < valid_to",
            name="promo_codes_valid_window",
        ),
    )

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    percent_off: Mapped[int]
    max_uses: Mapped[int | None]  # None: unlimited
    used: Mapped[int] = mapped_column(server_default="0")
    # Compared with the injected Clock (ADR-0006), so sim time decides when a code is live.
    valid_from: Mapped[datetime | None]
    valid_to: Mapped[datetime | None]


class Cart(Base):
    """A shopping cart owned by a user or by a guest (a cookie token), never both or neither.

    Closed carts are kept: checked_out ones link to orders, and merged guest carts feed fraud
    features ("was a guest cart", cart age). So uniqueness only covers *open* carts: two partial
    unique indexes, which also stop two concurrent requests from creating two open carts.
    "Abandoned" is not a status; it is derived from updated_at when needed.
    """

    __tablename__ = "carts"
    __table_args__ = (
        CheckConstraint("num_nonnulls(user_id, guest_token_hash) = 1", name="carts_one_owner"),
        CheckConstraint(_in("status", CART_STATUSES), name="carts_status_valid"),
        Index(
            "carts_one_open_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index(
            "carts_one_open_per_guest",
            "guest_token_hash",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # CASCADE: a cart holds no money, so it has no reason to outlive its user (unlike orders).
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Hash of the guest cookie token, like sessions.token_hash: a leaked table can't open carts.
    guest_token_hash: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(server_default="open")
    # The code the customer applied; checked again (dates, uses) whenever the cart is priced.
    promo_code: Mapped[str | None] = mapped_column(
        ForeignKey("promo_codes.code", ondelete="SET NULL")
    )
    # From the Clock (ADR-0006): cart age is a fraud feature and must follow sim time.
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class CartItem(Base):
    """One line in a cart: a product with its personalization (engraving text, later a voice
    message). The same product with different personalization is two lines; adding an identical
    line again bumps its quantity (INSERT ... ON CONFLICT on the unique constraint).

    The database only holds the invariant quantity > 0; the per-line maximum is store policy and
    lives in the API, so changing it needs no migration.
    """

    __tablename__ = "cart_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="cart_items_quantity_positive"),
        # NULLS NOT DISTINCT: otherwise two unpersonalized lines of one product would not collide.
        UniqueConstraint(
            "cart_id",
            "product_id",
            "personalization",
            name="cart_items_one_line_per_variant",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    cart_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"))
    # RESTRICT: products are deactivated, never deleted; checkout rejects inactive ones.
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"))
    quantity: Mapped[int]
    # {"engraving": "..."}, or NULL. none_as_null: a plain line must be NULL and not the JSON
    # value null, or it wouldn't collide with other plain lines of the product.
    personalization: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    added_at: Mapped[datetime]


SHIPMENT_STATUSES = ("pending", "on_hold", "processing", "shipped", "delivered", "canceled")
# Room for a card: a few short lines (text.clean_text also caps lines).
GIFT_MESSAGE_MAX = 250
SENDER_NAME_MAX = 60  # who a gift card is from
# How a shipment travels (ADR-0019): a parcel by carrier, or flowers by a local florist on a date.
SHIPMENT_KINDS = ("parcel", "flowers")


class Shipment(Base):
    """One delivery to one address. An order has a parcel, flowers (delivered by a florist on
    `delivery_date`), or both (ADR-0019); split pairs (deferred, ADR-0009) would add more.

    A gift (S3) goes to someone else: `is_gift`, an optional message for the card, and
    `hide_prices` for the packing slip. All copied in at checkout, like the address.

    The address is copied in, not referenced: the saved address can be deleted later, but where an
    order went must not change. `address_hash` is the saved address's `normalized_hash`, so
    "how many accounts ship to this place" is a query over shipments, the reshipper signal.
    """

    __tablename__ = "shipments"
    __table_args__ = (
        CheckConstraint(_in("country", COUNTRY_CODES), name="shipments_country_supported"),
        CheckConstraint("shipping_cents >= 0", name="shipments_shipping_non_negative"),
        CheckConstraint(_in("status", SHIPMENT_STATUSES), name="shipments_status_valid"),
        # Only a gift has a message or hidden prices.
        CheckConstraint(
            "is_gift OR (gift_message IS NULL AND NOT hide_prices)",
            name="shipments_gift_fields_only_on_gifts",
        ),
        CheckConstraint(
            f"char_length(gift_message) BETWEEN 1 AND {GIFT_MESSAGE_MAX}",
            name="shipments_gift_message_length",
        ),
        CheckConstraint(_in("kind", SHIPMENT_KINDS), name="shipments_kind_valid"),
        # Flowers arrive on the day the customer picked; a parcel has no such day.
        CheckConstraint(
            "(kind = 'flowers') = (delivery_date IS NOT NULL)",
            name="shipments_delivery_date_only_for_flowers",
        ),
        # The target of order_items' composite foreign key: an item's shipment must belong to
        # the item's own order, enforced by the database rather than trusted to checkout code.
        UniqueConstraint("id", "order_id", name="shipments_id_order_id_key"),
        Index("shipments_order_id_idx", "order_id"),
        Index("shipments_address_hash_idx", "address_hash"),
        CheckConstraint(
            "next_move_at IS NULL OR status IN ('pending', 'processing', 'shipped')",
            name="shipments_due_only_while_moving",
        ),
        # The worker's queue: only shipments on their way are in it.
        Index(
            "shipments_due_idx",
            "next_move_at",
            postgresql_where=text("next_move_at IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # CASCADE: a shipment is part of its order. Orders themselves are never deleted.
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    recipient_name: Mapped[str] = mapped_column(String(100))
    line1: Mapped[str] = mapped_column(String(200))
    line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100))
    region: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str] = mapped_column(String(20))
    country: Mapped[str] = mapped_column(String(2))
    address_hash: Mapped[str] = mapped_column(String(64))
    shipping_cents: Mapped[int]  # this shipment's flat price (ADR-0010)
    status: Mapped[str] = mapped_column(server_default="pending")
    created_at: Mapped[datetime]
    is_gift: Mapped[bool] = mapped_column(server_default=false())
    gift_message: Mapped[str | None] = mapped_column(String(GIFT_MESSAGE_MAX))
    hide_prices: Mapped[bool] = mapped_column(server_default=false())
    kind: Mapped[str] = mapped_column(String(20), server_default="parcel")
    delivery_date: Mapped[date | None]
    # When the worker moves it on (fulfillment.py). None: not paid yet, on hold, or done.
    next_move_at: Mapped[datetime | None]
    shipped_at: Mapped[datetime | None]
    delivered_at: Mapped[datetime | None]


class OrderItem(Base):
    """A line of an order, with the price it was sold at. Products are never deleted, but their
    prices change: the order keeps what the customer actually paid."""

    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="order_items_quantity_positive"),
        CheckConstraint("unit_price_cents >= 0", name="order_items_unit_price_non_negative"),
        ForeignKeyConstraint(
            ["shipment_id", "order_id"],
            ["shipments.id", "shipments.order_id"],
            name="order_items_shipment_same_order_fkey",
        ),
        Index("order_items_order_id_idx", "order_id"),
        Index("order_items_shipment_id_idx", "shipment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"))
    # Null only for items that don't ship: e-gift cards (S4). Every S2 item has one.
    shipment_id: Mapped[uuid.UUID | None]
    quantity: Mapped[int]
    unit_price_cents: Mapped[int]
    # Copied from the cart line at checkout: what to engrave.
    personalization: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


PAYMENT_PROVIDERS = ("stripe", "fake")
# `pending`: created on the provider's side and saved, no card charged yet (ADR-0015).
# `authorized`: the money is held on the card for review (manual capture, S6), not taken.
# `canceled`: canceled on the provider's side, so it can never be charged (ADR-0017); a hold is
# released. Refunds and disputes stay on the order (ORDER_STATUSES).
PAYMENT_STATUSES = ("pending", "requires_action", "authorized", "succeeded", "declined", "canceled")


class Payment(Base):
    """The card part of an order, as the payment provider saw it (one PaymentIntent on Stripe).

    One per order, enforced by a unique constraint: a second charge for the same order fails its
    insert instead of reaching the customer's card statement twice. A declined order is never
    retried; checking out again creates a new order (ADR-0011), and so a new payment.

    The row is saved before any card is charged, as `pending` (ADR-0015): if the charge's answer
    is lost, the webhook still finds the payment, and a retry confirms the same one. The card
    columns describe the card that was charged (or last tried).

    Card details are the provider's preview of the card, never the number: brand, issuing
    country, funding type, and a keyed hash of the provider's card fingerprint ("this card was
    used on five accounts" without storing anything that identifies the card outside our system).
    """

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(_in("provider", PAYMENT_PROVIDERS), name="payments_provider_valid"),
        CheckConstraint(_in("status", PAYMENT_STATUSES), name="payments_status_valid"),
        CheckConstraint("amount_cents > 0", name="payments_amount_positive"),
        UniqueConstraint("order_id", name="payments_order_id_key"),
        # Webhooks (next) find the payment by the provider's ID.
        UniqueConstraint(
            "provider", "provider_payment_id", name="payments_provider_payment_id_key"
        ),
        Index("payments_card_fingerprint_hash_idx", "card_fingerprint_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # RESTRICT: payments are financial records, like orders.
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"))
    provider: Mapped[str]
    provider_payment_id: Mapped[str] = mapped_column(String(255))
    status: Mapped[str]
    amount_cents: Mapped[int]
    currency: Mapped[str] = mapped_column(String(3))
    card_brand: Mapped[str] = mapped_column(String(20))
    card_country: Mapped[str | None] = mapped_column(String(2))
    card_funding: Mapped[str | None] = mapped_column(String(20))
    card_fingerprint_hash: Mapped[str | None] = mapped_column(String(64))
    # The provider's reason (e.g. insufficient_funds). Stored for features and support, never
    # shown to the customer: specific decline reasons help card testers sort their stolen cards.
    decline_code: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime]
    # When the money was held for review (the hold lasts 7 days for an online card payment).
    authorized_at: Mapped[datetime | None]
    captured_at: Mapped[datetime | None]


WEBHOOK_EVENT_STATUSES = ("pending", "processed", "failed")


class WebhookEvent(Base):
    """A payment provider's notification, stored when it arrives and applied later by the worker.

    The endpoint only checks the signature and inserts here, so Stripe gets its 200 in
    milliseconds and never retries because we were slow. The unique provider event ID makes a
    second delivery of the same event a no-op (Stripe delivers at least once).

    `pending` events are picked by the worker when `process_after` has passed: an event can
    arrive before the /pay request that created its payment has committed, so it waits and tries
    again. `failed` means it gave up after too many attempts and needs a person.
    """

    __tablename__ = "webhook_events"
    __table_args__ = (
        CheckConstraint(_in("provider", PAYMENT_PROVIDERS), name="webhook_events_provider_valid"),
        CheckConstraint(_in("status", WEBHOOK_EVENT_STATUSES), name="webhook_events_status_valid"),
        UniqueConstraint(
            "provider", "provider_event_id", name="webhook_events_provider_event_id_key"
        ),
        # The worker's queue: only pending rows, in the order they can run.
        Index(
            "webhook_events_pending_idx",
            "process_after",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    provider: Mapped[str]
    provider_event_id: Mapped[str] = mapped_column(String(255))
    type: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(server_default="pending")
    attempts: Mapped[int] = mapped_column(server_default="0")
    last_error: Mapped[str | None]
    received_at: Mapped[datetime]
    process_after: Mapped[datetime]
    processed_at: Mapped[datetime | None]


IDEMPOTENCY_KEY_MAX_LENGTH = 255
# Like Stripe: after a day, a key counts as new again.
IDEMPOTENCY_KEY_TTL_HOURS = 24


class IdempotencyKey(Base):
    """The first answer to a request sent with an `Idempotency-Key` header, so a retry with the
    same key gets the same answer instead of being run again (e.g. /pay after a lost response).

    Scoped to the user: one customer's key can't collide with, or read, another's saved answer.
    `request_hash` is the SHA-256 of what the request asked for (path and body); the same key
    with a different request is refused, not replayed. Written in the same transaction as the
    work it describes, so a saved answer always matches what was committed. Only successful
    (200) answers are saved: an error stays retryable.
    """

    __tablename__ = "idempotency_keys"
    __table_args__ = (
        UniqueConstraint("user_id", "key", name="idempotency_keys_user_id_key_key"),
        CheckConstraint(
            "response_status BETWEEN 100 AND 599", name="idempotency_keys_status_valid"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # CASCADE: a saved answer is a convenience for retries, not a record; it has no reason to
    # outlive its user (orders, which are records, use RESTRICT).
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(IDEMPOTENCY_KEY_MAX_LENGTH))
    request_hash: Mapped[str] = mapped_column(String(64))  # SHA-256 hex
    response_status: Mapped[int]
    response_body: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # From the Clock (ADR-0006), like every other event time; expiry is judged against it.
    created_at: Mapped[datetime]


GIFT_CARD_STATUSES = ("pending", "scheduled", "issued", "canceled")


class GiftCard(Base):
    """One e-gift card, bought in an order and emailed to someone (gift_cards.py). Three $50
    cards are three rows, each with its own code.

    `pending` with its order, `scheduled` once paid, `issued` when the email with its code went
    out; `canceled` with an order that didn't happen. Only an issued card has a code, and only
    the code's hash is here (ADR-0021).

    There is no balance column: the balance is the sum of the card's entries (GiftCardEntry).
    """

    __tablename__ = "gift_cards"
    __table_args__ = (
        CheckConstraint("initial_cents > 0", name="gift_cards_initial_positive"),
        CheckConstraint(_in("status", GIFT_CARD_STATUSES), name="gift_cards_status_valid"),
        CheckConstraint(
            "(status IN ('pending', 'scheduled', 'canceled')) = (code_hash IS NULL)",
            name="gift_cards_code_only_once_issued",
        ),
        CheckConstraint(
            "voided_at IS NULL OR status = 'issued'", name="gift_cards_voided_after_issue"
        ),
        UniqueConstraint("code_hash", name="gift_cards_code_hash_key"),
        Index("gift_cards_order_id_idx", "order_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    initial_cents: Mapped[int]
    status: Mapped[str] = mapped_column(server_default="pending")
    recipient_email: Mapped[str] = mapped_column(String(320))
    sender_name: Mapped[str] = mapped_column(String(SENDER_NAME_MAX))
    message: Mapped[str | None] = mapped_column(String(GIFT_MESSAGE_MAX))
    send_at: Mapped[datetime]
    created_at: Mapped[datetime]
    issued_at: Mapped[datetime | None]
    code_hash: Mapped[str | None] = mapped_column(String(64))
    code_last4: Mapped[str | None] = mapped_column(String(4))  # to tell cards apart on a page
    # Taken back (ADR-0024). Orders that hold money on the card may still be paid; what they give
    # back instead is voided too.
    voided_at: Mapped[datetime | None]


GIFT_CARD_ENTRY_KINDS = ("issue", "reserve", "release", "spend", "void")


class GiftCardEntry(Base):
    """One change to a gift card's balance (gift_card_ledger.py). Rows are only ever added: a
    trigger refuses updates and deletes, and a mistake is corrected with another entry."""

    __tablename__ = "gift_card_ledger"
    __table_args__ = (
        CheckConstraint(_in("kind", GIFT_CARD_ENTRY_KINDS), name="gift_card_ledger_kind_valid"),
        CheckConstraint(
            "CASE WHEN kind IN ('issue', 'release') THEN amount_cents > 0"
            " ELSE amount_cents < 0 END",
            name="gift_card_ledger_sign_matches_kind",
        ),
        CheckConstraint(
            "(kind IN ('reserve', 'release', 'spend')) = (order_id IS NOT NULL)",
            name="gift_card_ledger_order_when_paying",
        ),
        Index("gift_card_ledger_card_idx", "gift_card_id"),
        Index("gift_card_ledger_order_idx", "order_id"),
        Index(
            "gift_card_ledger_issued_once",
            "gift_card_id",
            unique=True,
            postgresql_where=text("kind = 'issue'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    gift_card_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gift_cards.id", ondelete="RESTRICT")
    )
    # The order that holds or spends the money; none for issue and void.
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"))
    kind: Mapped[str]
    amount_cents: Mapped[int]  # signed: what it does to the balance
    at: Mapped[datetime]


AUDIT_ACTIONS = (
    "gift_card.void",
    "gift_card.resend",
    "review.approve",
    "review.reject",
    "blocklist.add",
    "blocklist.remove",
)
AUDIT_NOTE_MAX = 500


class AuditLogEntry(Base):
    """Something an admin did: who, what, to which row, why (admin_api.py). Written in the same
    transaction as the change. Append-only, enforced by a trigger."""

    __tablename__ = "audit_log"
    __table_args__ = (
        CheckConstraint(_in("action", AUDIT_ACTIONS), name="audit_log_action_valid"),
        Index("audit_log_target_id_idx", "target_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    at: Mapped[datetime]  # from the Clock (ADR-0006)
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    action: Mapped[str]
    target_id: Mapped[uuid.UUID]  # the action says of what; no foreign key, targets differ
    note: Mapped[str] = mapped_column(String(AUDIT_NOTE_MAX))


GIFT_CARD_LOOKUP_SOURCES = ("balance", "checkout")


class GiftCardLookup(Base):
    """Someone typed a gift card code: every balance check, and the wrong codes at checkout. The
    signal for code guessing (many misses) and for draining stolen codes (one device, many
    cards). Append-only. Like login_events, requests refused by a rate limit aren't recorded.

    A miss has no card, and what was typed isn't stored: it may be a typo in a real code."""

    __tablename__ = "gift_card_lookups"
    __table_args__ = (
        CheckConstraint(
            _in("source", GIFT_CARD_LOOKUP_SOURCES), name="gift_card_lookups_source_valid"
        ),
        Index("gift_card_lookups_device_id_event_time_idx", "device_id", "event_time"),
        Index("gift_card_lookups_gift_card_id_idx", "gift_card_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    event_time: Mapped[datetime]  # from the Clock (ADR-0006)
    source: Mapped[str]
    # None: no card has this code.
    gift_card_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("gift_cards.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"))
    ip: Mapped[str | None] = mapped_column(INET)


# `order_not_confirmed`: a review canceled the order (ADR-0029). It never says why.
EMAIL_KINDS = ("order_confirmation", "gift_card", "order_not_confirmed")
EMAIL_STATUSES = ("pending", "sent", "failed", "canceled")


class Email(Base):
    """An email the store owes a customer, queued in the same transaction as the change it
    announces and sent later by store-worker (ADR-0013).

    Queuing instead of sending inline: if the mail server is down, the order still commits and
    the email waits here; if the transaction rolls back, there is nothing to send. The address
    and body are not stored: the worker builds the message from the order when it sends, so
    customer details aren't copied into another table.

    One confirmation per order and one email per gift card (a unique constraint): a repeated
    webhook, or /pay and the webhook both reporting the payment, can never queue a second.
    Delivery is at
    least once: a worker that crashes after sending but before committing sends it again.
    """

    __tablename__ = "emails"
    __table_args__ = (
        CheckConstraint(_in("kind", EMAIL_KINDS), name="emails_kind_valid"),
        CheckConstraint(_in("status", EMAIL_STATUSES), name="emails_status_valid"),
        CheckConstraint(
            "(kind = 'gift_card') = (gift_card_id IS NOT NULL)",
            name="emails_gift_card_has_its_card",
        ),
        UniqueConstraint(
            "order_id",
            "kind",
            "gift_card_id",
            name="emails_one_of_each",
            postgresql_nulls_not_distinct=True,
        ),
        # The worker's queue: only pending rows, in the order they can be sent.
        Index("emails_pending_idx", "send_after", postgresql_where=text("status = 'pending'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # CASCADE: an email is part of its order, like a shipment. Orders themselves are never deleted.
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(50))
    gift_card_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("gift_cards.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(server_default="pending")
    attempts: Mapped[int] = mapped_column(server_default="0")
    last_error: Mapped[str | None]
    created_at: Mapped[datetime]
    send_after: Mapped[datetime]  # moved forward by the worker's backoff after a failed send
    sent_at: Mapped[datetime | None]


class OutboxEvent(Base):
    """A message for Kafka, written in the same transaction as the change it describes
    (transactional outbox, S5). The relay publishes unpublished rows in id order and sets
    published_at. Either the change and its event both commit or neither does: no lost events,
    no events about changes that were rolled back. A row may be published more than once (the
    relay can crash between sending and marking); consumers deduplicate on event_id."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("event_id", name="outbox_events_event_id_key"),
        Index("outbox_events_unpublished_idx", "id", postgresql_where=text("published_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    event_id: Mapped[uuid.UUID]
    topic: Mapped[str] = mapped_column(String(249))  # Kafka's longest topic name
    # The Kafka key. On `store.events` a user or device hash (the partition); on
    # `store.blocklist`, "kind:hash" (what compaction keeps the latest message of).
    key: Mapped[str] = mapped_column(String(80))
    value: Mapped[dict[str, Any]] = mapped_column(JSONB)  # the whole message, envelope included
    # Database time, not the Clock: when the row was written is operations, not data. The
    # event's own time is in the message.
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    published_at: Mapped[datetime | None]


RISK_DECISIONS = ("allow", "review", "block")
# Why the store's fallback decided (ADR-0028): no answer in time; PayGuard unreachable or
# saying it couldn't decide (503); any other failure, such as an answer that didn't parse.
RISK_FALLBACK_REASONS = ("timeout", "unavailable", "error")


class RiskDecision(Base):
    """What decided one payment attempt: PayGuard's answer, or the store's fallback when there
    was none (S6, ADR-0028). One row per attempt, so an order paid on the second try has two.
    The audit trail for a blocked customer, a review, and later the model's decisions."""

    __tablename__ = "risk_decisions"
    __table_args__ = (
        CheckConstraint(_in("decision", RISK_DECISIONS), name="risk_decisions_decision_valid"),
        CheckConstraint(
            _in("fallback_reason", RISK_FALLBACK_REASONS),
            name="risk_decisions_fallback_reason_valid",
        ),
        # A fallback decision says why; PayGuard's answer doesn't need a reason.
        CheckConstraint(
            "fallback_used = (fallback_reason IS NOT NULL)", name="risk_decisions_fallback_reason"
        ),
        UniqueConstraint("request_id", name="risk_decisions_request_id_key"),
        Index("risk_decisions_order_id_idx", "order_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # RESTRICT: an audit record outlives nothing it explains.
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"))
    request_id: Mapped[uuid.UUID]  # the request sent to PayGuard: joins with its decision log
    decision: Mapped[str]
    score: Mapped[float | None]
    rules_fired: Mapped[list[str]] = mapped_column(JSONB)
    reasons: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    model_version: Mapped[str] = mapped_column(String(100))
    latency_ms: Mapped[int]  # as the store measured it, the wait included
    fallback_used: Mapped[bool]
    fallback_reason: Mapped[str | None]
    decided_at: Mapped[datetime]  # the Clock: simulated time when the simulator drives the store


REVIEW_DECISIONS = ("approve", "reject")


class Review(Base):
    """An order held for review (S6): opened when the order goes `in_review`, decided once.

    A person approves or rejects it (admin_api.py). Nobody deciding by `decide_by` is a reject
    too, by the store (ADR-0029): a card hold lasts 7 days and the store doesn't let it run out.
    That reject has no `decided_by`, so a missed deadline is never read as a person saying
    "fraud" (labels, Phase 3). The note a person gives is in the audit log, with the action."""

    __tablename__ = "reviews"
    __table_args__ = (
        CheckConstraint(
            "decision IS NULL OR " + _in("decision", REVIEW_DECISIONS),
            name="reviews_decision_valid",
        ),
        CheckConstraint(
            "(decision IS NULL) = (decided_at IS NULL)", name="reviews_decided_has_a_time"
        ),
        CheckConstraint(
            "decided_by IS NULL OR decision IS NOT NULL", name="reviews_decided_by_only_decided"
        ),
        CheckConstraint(  # the deadline only ever rejects
            "decided_by IS NOT NULL OR decision IS DISTINCT FROM 'approve'",
            name="reviews_only_a_person_approves",
        ),
        Index(  # the open queue, and the worker's deadlines
            "reviews_open_decide_by_idx", "decide_by", postgresql_where=text("decision IS NULL")
        ),
    )

    # One review per order: an order goes into review at most once (orders.ALLOWED_FROM).
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="RESTRICT"), primary_key=True
    )
    opened_at: Mapped[datetime]  # the Clock, like everything about an order
    decide_by: Mapped[datetime]  # the store rejects it then, a day before the hold runs out
    decision: Mapped[str | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )  # the admin; None for the store's reject at the deadline
    decided_at: Mapped[datetime | None]


class Refund(Base):
    """Money given back on a card payment, one row per refund at the provider (S6, ADR-0030).

    Refunds are made in Stripe's Dashboard for now, and the store hears of each from its
    `refund.created` event. The provider's refund ID is unique, so the same event twice adds
    nothing. A payment can have several, partial ones; once they add up to what was taken, the
    order is `refunded` and the sale undone (`payment_events.py`)."""

    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="refunds_amount_positive"),
        UniqueConstraint("provider_refund_id", name="refunds_provider_refund_id_key"),
        Index("refunds_payment_id_idx", "payment_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # RESTRICT: refunds are financial records, like the payments they give back.
    payment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("payments.id", ondelete="RESTRICT"))
    provider_refund_id: Mapped[str] = mapped_column(String(255))
    amount_cents: Mapped[int]
    # The provider's reason, if one was given: `requested_by_customer`, `duplicate`, or
    # `fraudulent` (the person refunding thinks the card was stolen: a label, Phase 3).
    reason: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime]  # when the store heard of it (the Clock)


BLOCK_KINDS = ("card", "device", "user", "address")


class BlocklistEntry(Base):
    """Something PayGuard blocks whatever else it sees: a card, a device, an account or an address,
    as the same keyed hash PayGuard gets in `/decide` (S6, ADR-0031). The source of truth:
    PayGuard's Redis set is a copy, fed by `blocklist.changed` events on the compacted
    `store.blocklist` topic, and rebuilt from that topic when Redis comes back empty.

    Only a person adds to it, by rejecting a review and ticking what to block; the store's reject
    at the deadline blocks nothing (ADR-0029). Removing an entry keeps the row (who, when) for
    the audit trail, and blocking the same thing again makes a new row. At most one entry per
    thing is active."""

    __tablename__ = "blocklist"
    __table_args__ = (
        CheckConstraint(_in("kind", BLOCK_KINDS), name="blocklist_kind_valid"),
        CheckConstraint(
            "(removed_at IS NULL) = (removed_by IS NULL)", name="blocklist_removed_by_someone"
        ),
        Index(
            "blocklist_active_key",
            "kind",
            "value_hash",
            unique=True,
            postgresql_where=text("removed_at IS NULL"),
        ),
        Index("blocklist_order_id_idx", "order_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    kind: Mapped[str] = mapped_column(String(10))
    value_hash: Mapped[str] = mapped_column(String(64))  # keyed hash, as in the risk request
    # The rejected order it came from. RESTRICT: an audit record outlives nothing it explains.
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"))
    added_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    added_at: Mapped[datetime]  # the Clock
    removed_at: Mapped[datetime | None]
    removed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
