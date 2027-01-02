"""Message contracts for `store.events`: what the Spool store publishes (STOREFRONT.md section 9).

The store builds these and writes them to its outbox; PayGuard's consumers read them back with
`parse_store_event`. One module for both sides, so producer and consumers can't disagree.

- Envelope: every event has `event_id`, `event_type`, `schema_version`, `event_time` and a
  `payload`. `event_id` is what consumers deduplicate on: delivery is at-least-once.
- Versions are per event type (ADR-0025): `order.created` can move to v2 while `user.logged_in`
  stays at v1. A breaking change adds a new model next to the old one; both stay parseable.
- Strict producer, tolerant consumers: building an event with an unknown field fails (a typo
  fails in tests), while `parse_store_event` ignores fields it doesn't know. So adding an
  optional field needs no new version; renaming, removing or changing a field's meaning does.
- No personal data. People, devices, IPs, addresses, emails and cards appear only as keyed
  hashes (`Hash`); names, emails, messages and engravings never appear. Order, shipment, payment
  and gift card IDs are our own random UUIDs and stay as they are, so labels can join back.
- `event_time` is the store's Clock (ADR-0006): simulated time when the simulator drives it.
"""

from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    StringConstraints,
    Tag,
    TypeAdapter,
    field_validator,
    model_validator,
)

STORE_EVENTS_TOPIC = "store.events"
# What PayGuard blocks, one compacted topic apart from `store.events`: see BlocklistChangedEvent.
BLOCKLIST_TOPIC = "store.blocklist"

# A keyed hash (HMAC-SHA256, hex) of an identifier. The pattern makes a raw email or IP fail
# validation instead of reaching Kafka.
Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Cents = Annotated[int, Field(ge=0)]
PositiveCents = Annotated[int, Field(gt=0)]
Quantity = Annotated[int, Field(ge=1)]
Country = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]  # ISO 3166-1 alpha-2
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]  # ISO 4217, e.g. USD
# Category slugs and provider codes are plain strings, not Literals: a new category or a new
# decline code isn't a breaking change, and a Literal would send it to the dead-letter topic.
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=32)]
Code = Annotated[str, StringConstraints(min_length=1, max_length=50)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Actor(_Model):
    """Who made the request, for events a customer's request causes (not the worker's)."""

    device_id_hash: Hash
    ip_hash: Hash | None  # None when the store couldn't tell the client's IP


class Card(_Model):
    """The provider's description of the card. Never the number."""

    brand: Code
    country: Country | None
    funding: Code | None  # credit, debit, prepaid, unknown
    fingerprint_hash: Hash | None  # same card, same hash, across accounts


# --- payloads --------------------------------------------------------------------------------


class SignupAttempt(_Model):
    user_id_hash: Hash | None  # the new account; None when the signup failed
    email_hash: Hash  # also set for failures: "one device, many emails" stays countable
    success: bool
    failure_reason: Literal["email_taken"] | None
    actor: Actor

    @model_validator(mode="after")
    def _reason_iff_failed(self) -> Self:
        return _check_failure_reason(self, self.success, self.failure_reason)


class LoginAttempt(_Model):
    user_id_hash: Hash | None  # None when no account has this email
    email_hash: Hash
    success: bool
    failure_reason: Literal["unknown_email", "wrong_password", "account_disabled"] | None
    actor: Actor

    @model_validator(mode="after")
    def _reason_iff_failed(self) -> Self:
        return _check_failure_reason(self, self.success, self.failure_reason)


def _check_failure_reason[M: BaseModel](model: M, success: bool, reason: str | None) -> M:
    if success == (reason is not None):
        raise ValueError("failure_reason is set exactly when success is false")
    return model


class PasswordChanged(_Model):
    user_id_hash: Hash
    actor: Actor


class AddressAdded(_Model):
    user_id_hash: Hash
    address_id: UUID
    address_hash: Hash  # of the normalized address: the same place, however it was typed
    country: Country
    actor: Actor


class CartItemAdded(_Model):
    cart_id: UUID
    user_id_hash: Hash | None  # None for a guest cart
    product_id: UUID
    category: Slug
    quantity: Quantity  # how many were added
    unit_price_cents: PositiveCents
    personalized: bool  # an engraving or voice message was added (never its content)
    actor: Actor


class CartItemRemoved(_Model):
    cart_id: UUID
    user_id_hash: Hash | None
    product_id: UUID
    quantity: Quantity  # how many were removed
    actor: Actor


class CartMerged(_Model):
    """A guest cart joined the account's cart at login. Adopting it (the account had no cart)
    counts too: then both IDs are the same cart."""

    from_cart_id: UUID
    into_cart_id: UUID
    user_id_hash: Hash
    item_count: Annotated[int, Field(ge=0)]  # lines that came from the guest cart
    actor: Actor


class OrderItem(_Model):
    product_id: UUID
    category: Slug
    quantity: Quantity
    unit_price_cents: PositiveCents
    personalized: bool
    shipment_id: UUID | None  # None for digital items (gift cards)


class OrderShipment(_Model):
    shipment_id: UUID
    kind: Literal["parcel", "flowers"]
    country: Country
    address_hash: Hash
    is_gift: bool
    delivery_date: date | None  # flowers only


class OrderCreated(_Model):
    order_id: UUID
    cart_id: UUID
    user_id_hash: Hash
    currency: Currency
    subtotal_cents: Cents
    shipping_cents: Cents
    discount_cents: Cents
    gift_card_cents: Cents  # paid with gift cards
    total_cents: Cents
    card_amount_cents: Cents  # left for the card: total minus gift cards
    promo_code_used: bool
    is_gift: bool
    items: Annotated[tuple[OrderItem, ...], Field(min_length=1)]
    shipments: tuple[OrderShipment, ...]  # empty when only digital items were bought
    actor: Actor

    @model_validator(mode="after")
    def _amounts_add_up(self) -> Self:
        if self.total_cents != self.subtotal_cents + self.shipping_cents - self.discount_cents:
            raise ValueError("total_cents must be subtotal + shipping - discount")
        if self.card_amount_cents != self.total_cents - self.gift_card_cents:
            raise ValueError("card_amount_cents must be total - gift cards")
        shipment_ids = {shipment.shipment_id for shipment in self.shipments}
        if any(i.shipment_id is not None and i.shipment_id not in shipment_ids for i in self.items):
            raise ValueError("every item's shipment must be one of the order's shipments")
        return self


class RiskDecided(_Model):
    order_id: UUID
    user_id_hash: Hash
    decision: Literal["allow", "review", "block"]
    score: Annotated[float, Field(ge=0, le=1)] | None  # None: rules decided, no model score
    rules_fired: tuple[Code, ...]
    model_version: Code | None
    latency_ms: Annotated[int, Field(ge=0)]
    fallback_used: bool  # PayGuard timed out or failed; the store's fallback policy decided


class PaymentAuthorized(_Model):
    """The card's bank approved the amount. With automatic capture it's captured right after."""

    order_id: UUID
    payment_id: UUID
    user_id_hash: Hash
    amount_cents: PositiveCents
    currency: Currency
    capture: Literal["automatic", "manual"]  # manual: held for review
    card: Card


class PaymentCaptured(_Model):
    order_id: UUID
    payment_id: UUID
    user_id_hash: Hash
    amount_cents: PositiveCents
    currency: Currency


class PaymentDeclined(_Model):
    order_id: UUID
    payment_id: UUID
    user_id_hash: Hash
    amount_cents: PositiveCents
    currency: Currency
    card: Card
    decline_code: Code | None  # the provider's reason; never shown to the customer


class PaymentCanceled(_Model):
    order_id: UUID
    payment_id: UUID
    user_id_hash: Hash
    amount_cents: PositiveCents
    currency: Currency


class PaymentRefunded(_Model):
    order_id: UUID
    payment_id: UUID
    user_id_hash: Hash
    amount_cents: PositiveCents  # this refund
    currency: Currency
    full: bool  # everything captured has now been refunded
    # The provider's reason, if the person refunding gave one: `fraudulent` says they think the
    # card was stolen (a label), `requested_by_customer` and `duplicate` don't.
    reason: Code | None = None


class ReviewDecided(_Model):
    order_id: UUID
    user_id_hash: Hash  # the customer
    decision: Literal["approve", "reject"]
    # None: nobody decided in time, and the store rejected it at the deadline (ADR-0029). Not
    # a person's judgment, so not a fraud label.
    reviewer_id_hash: Hash | None

    @model_validator(mode="after")
    def _only_a_person_approves(self) -> Self:
        if self.decision == "approve" and self.reviewer_id_hash is None:
            raise ValueError("an approval has a reviewer: the deadline only rejects")
        return self


class DisputeCreated(_Model):
    """A real dispute (the money is taken back), not a bank's inquiry."""

    order_id: UUID
    payment_id: UUID
    user_id_hash: Hash
    amount_cents: PositiveCents
    currency: Currency
    reason: Code  # the provider's, e.g. fraudulent, product_not_received


class ShipmentMoved(_Model):
    """One payload for every shipment move: released, shipped, delivered, canceled."""

    shipment_id: UUID
    order_id: UUID
    user_id_hash: Hash
    kind: Literal["parcel", "flowers"]


class GiftCardIssued(_Model):
    """The code was emailed to the recipient: from now on the card can be spent."""

    gift_card_id: UUID
    order_id: UUID
    user_id_hash: Hash  # the buyer
    amount_cents: PositiveCents
    recipient_email_hash: Hash  # many accounts sending to one inbox is a signal


class GiftCardBalanceChecked(_Model):
    """Someone typed a code: a balance check, or a wrong code at checkout."""

    source: Literal["balance", "checkout"]
    gift_card_id: UUID | None  # None: no card has that code
    user_id_hash: Hash | None  # None when not logged in
    actor: Actor

    @property
    def found(self) -> bool:
        return self.gift_card_id is not None


class GiftCardRedeemed(_Model):
    gift_card_id: UUID
    order_id: UUID
    user_id_hash: Hash  # who spent it, not who bought it
    amount_cents: PositiveCents


class GiftCardVoided(_Model):
    gift_card_id: UUID
    user_id_hash: Hash  # the buyer
    amount_cents: Cents  # what was left and taken back
    reason: Literal["admin", "dispute", "refund"]


# --- envelopes -------------------------------------------------------------------------------


class _Envelope(_Model):
    event_id: UUID  # unique per event, kept on retries: what consumers deduplicate on
    event_time: AwareDatetime

    @field_validator("event_time")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class UserSignedUp(_Envelope):
    event_type: Literal["user.signed_up"] = "user.signed_up"
    schema_version: Literal[1] = 1
    payload: SignupAttempt


class UserLoggedIn(_Envelope):
    event_type: Literal["user.logged_in"] = "user.logged_in"
    schema_version: Literal[1] = 1
    payload: LoginAttempt


class UserPasswordChanged(_Envelope):
    event_type: Literal["user.password_changed"] = "user.password_changed"
    schema_version: Literal[1] = 1
    payload: PasswordChanged


class AddressAddedEvent(_Envelope):
    event_type: Literal["address.added"] = "address.added"
    schema_version: Literal[1] = 1
    payload: AddressAdded


class CartItemAddedEvent(_Envelope):
    event_type: Literal["cart.item_added"] = "cart.item_added"
    schema_version: Literal[1] = 1
    payload: CartItemAdded


class CartItemRemovedEvent(_Envelope):
    event_type: Literal["cart.item_removed"] = "cart.item_removed"
    schema_version: Literal[1] = 1
    payload: CartItemRemoved


class CartMergedEvent(_Envelope):
    event_type: Literal["cart.merged"] = "cart.merged"
    schema_version: Literal[1] = 1
    payload: CartMerged


class OrderCreatedEvent(_Envelope):
    event_type: Literal["order.created"] = "order.created"
    schema_version: Literal[1] = 1
    payload: OrderCreated


class RiskDecidedEvent(_Envelope):
    event_type: Literal["risk.decided"] = "risk.decided"
    schema_version: Literal[1] = 1
    payload: RiskDecided


class PaymentAuthorizedEvent(_Envelope):
    event_type: Literal["payment.authorized"] = "payment.authorized"
    schema_version: Literal[1] = 1
    payload: PaymentAuthorized


class PaymentCapturedEvent(_Envelope):
    event_type: Literal["payment.captured"] = "payment.captured"
    schema_version: Literal[1] = 1
    payload: PaymentCaptured


class PaymentDeclinedEvent(_Envelope):
    event_type: Literal["payment.declined"] = "payment.declined"
    schema_version: Literal[1] = 1
    payload: PaymentDeclined


class PaymentCanceledEvent(_Envelope):
    event_type: Literal["payment.canceled"] = "payment.canceled"
    schema_version: Literal[1] = 1
    payload: PaymentCanceled


class PaymentRefundedEvent(_Envelope):
    event_type: Literal["payment.refunded"] = "payment.refunded"
    schema_version: Literal[1] = 1
    payload: PaymentRefunded


class ReviewDecidedEvent(_Envelope):
    event_type: Literal["review.decided"] = "review.decided"
    schema_version: Literal[1] = 1
    payload: ReviewDecided


class DisputeCreatedEvent(_Envelope):
    event_type: Literal["dispute.created"] = "dispute.created"
    schema_version: Literal[1] = 1
    payload: DisputeCreated


class ShipmentReleased(_Envelope):
    event_type: Literal["shipment.released"] = "shipment.released"
    schema_version: Literal[1] = 1
    payload: ShipmentMoved


class ShipmentShipped(_Envelope):
    event_type: Literal["shipment.shipped"] = "shipment.shipped"
    schema_version: Literal[1] = 1
    payload: ShipmentMoved


class ShipmentDelivered(_Envelope):
    event_type: Literal["shipment.delivered"] = "shipment.delivered"
    schema_version: Literal[1] = 1
    payload: ShipmentMoved


class ShipmentCanceled(_Envelope):
    event_type: Literal["shipment.canceled"] = "shipment.canceled"
    schema_version: Literal[1] = 1
    payload: ShipmentMoved


class GiftCardIssuedEvent(_Envelope):
    event_type: Literal["gift_card.issued"] = "gift_card.issued"
    schema_version: Literal[1] = 1
    payload: GiftCardIssued


class GiftCardBalanceCheckedEvent(_Envelope):
    event_type: Literal["gift_card.balance_checked"] = "gift_card.balance_checked"
    schema_version: Literal[1] = 1
    payload: GiftCardBalanceChecked


class GiftCardRedeemedEvent(_Envelope):
    event_type: Literal["gift_card.redeemed"] = "gift_card.redeemed"
    schema_version: Literal[1] = 1
    payload: GiftCardRedeemed


class GiftCardVoidedEvent(_Envelope):
    event_type: Literal["gift_card.voided"] = "gift_card.voided"
    schema_version: Literal[1] = 1
    payload: GiftCardVoided


# --- parsing ---------------------------------------------------------------------------------


def _tag(value: Any) -> str | None:
    """ "order.created/1": picks the model from the event's type and version together."""
    if isinstance(value, dict):
        event_type, version = value.get("event_type"), value.get("schema_version")
    else:
        event_type = getattr(value, "event_type", None)
        version = getattr(value, "schema_version", None)
    if not isinstance(event_type, str) or type(version) is not int:
        return None  # pydantic reports it as a validation error
    return f"{event_type}/{version}"


StoreEvent = Annotated[
    Annotated[UserSignedUp, Tag("user.signed_up/1")]
    | Annotated[UserLoggedIn, Tag("user.logged_in/1")]
    | Annotated[UserPasswordChanged, Tag("user.password_changed/1")]
    | Annotated[AddressAddedEvent, Tag("address.added/1")]
    | Annotated[CartItemAddedEvent, Tag("cart.item_added/1")]
    | Annotated[CartItemRemovedEvent, Tag("cart.item_removed/1")]
    | Annotated[CartMergedEvent, Tag("cart.merged/1")]
    | Annotated[OrderCreatedEvent, Tag("order.created/1")]
    | Annotated[RiskDecidedEvent, Tag("risk.decided/1")]
    | Annotated[PaymentAuthorizedEvent, Tag("payment.authorized/1")]
    | Annotated[PaymentCapturedEvent, Tag("payment.captured/1")]
    | Annotated[PaymentDeclinedEvent, Tag("payment.declined/1")]
    | Annotated[PaymentCanceledEvent, Tag("payment.canceled/1")]
    | Annotated[PaymentRefundedEvent, Tag("payment.refunded/1")]
    | Annotated[ReviewDecidedEvent, Tag("review.decided/1")]
    | Annotated[DisputeCreatedEvent, Tag("dispute.created/1")]
    | Annotated[ShipmentReleased, Tag("shipment.released/1")]
    | Annotated[ShipmentShipped, Tag("shipment.shipped/1")]
    | Annotated[ShipmentDelivered, Tag("shipment.delivered/1")]
    | Annotated[ShipmentCanceled, Tag("shipment.canceled/1")]
    | Annotated[GiftCardIssuedEvent, Tag("gift_card.issued/1")]
    | Annotated[GiftCardBalanceCheckedEvent, Tag("gift_card.balance_checked/1")]
    | Annotated[GiftCardRedeemedEvent, Tag("gift_card.redeemed/1")]
    | Annotated[GiftCardVoidedEvent, Tag("gift_card.voided/1")],
    Discriminator(_tag),
]

_store_event: TypeAdapter[StoreEvent] = TypeAdapter(StoreEvent)


def partition_key(event: StoreEvent) -> str:
    """The Kafka key: the user's hash, so one user's events stay in order on one partition. Events
    with no account yet (a guest cart, a login to an unknown email) use the device's hash."""
    payload = event.payload
    if payload.user_id_hash is not None:
        return payload.user_id_hash
    return payload.actor.device_id_hash  # every payload whose user can be missing has an actor


def parse_store_event(message: str | bytes) -> StoreEvent:
    """Read a message from `store.events`. Fields this version doesn't know are ignored, so the
    producer can add optional fields first. An unknown type or version, or a message that breaks
    the contract, raises `pydantic.ValidationError`: the consumer sends it to the dead-letter
    topic."""
    return _store_event.validate_json(message, extra="ignore")


def serialize_store_event(event: StoreEvent) -> bytes:
    """The JSON the store writes to the outbox and the relay publishes, unchanged."""
    return _store_event.dump_json(event)


# --- the blocklist ---------------------------------------------------------------------------

BlockKind = Literal["card", "device", "user", "address"]


class BlocklistChanged(_Model):
    entry_id: UUID  # the store's blocklist row: one add, then at most one removal
    kind: BlockKind
    value_hash: Hash  # as in the risk request: `card.fingerprint_hash`, `device.id_hash`, ...
    blocked: bool  # False: a person removed it
    order_id: UUID  # the rejected order it came from


class BlocklistChangedEvent(_Envelope):
    """On `store.blocklist`, not `store.events` (ADR-0031). The topic is compacted and keyed by
    `blocklist_key`: Kafka keeps at least the latest message per key for good, so reading it from
    the start gives the whole blocklist as it is now. That is how PayGuard rebuilds its Redis
    copy, and why every message is the entry's whole state, not a change to apply on top of
    something older."""

    event_type: Literal["blocklist.changed"] = "blocklist.changed"
    schema_version: Literal[1] = 1
    payload: BlocklistChanged


def blocklist_key(event: BlocklistChangedEvent) -> str:
    """The Kafka key, what compaction keeps one message of: the thing blocked, not the entry.
    Blocking a card again after it was removed replaces its removal."""
    return f"{event.payload.kind}:{event.payload.value_hash}"


def parse_blocklist_event(message: str | bytes) -> BlocklistChangedEvent:
    """Read a message from `store.blocklist`; tolerant like `parse_store_event`."""
    return BlocklistChangedEvent.model_validate_json(message, extra="ignore")
