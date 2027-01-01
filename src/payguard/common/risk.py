"""The risk contract: what the store sends to PayGuard's `POST /decide` and what comes back
(STOREFRONT.md section 7). One module for both sides, like `schemas.py` for the events.

- Strict both ways (`extra="forbid"`): this is a synchronous call between two services we
  deploy together, so an unknown field is a bug to catch in tests, not drift to tolerate. A
  breaking change bumps `schema_version`, and PayGuard serves both versions for a release.
- No personal data, as in the events: people, devices, IPs, addresses and cards only as keyed
  hashes. The store hashes before sending.
- `event_time` is the store's Clock: PayGuard's velocity windows run on it (simulated time when
  the simulator drives the store), never on PayGuard's own wall clock.
- `request_id` is the store's idempotency key: a retried request counts once in the velocity
  history and gets the same decision.
- Only what the store really knows. A field it would have to make up (no billing address, no
  express shipping, no record of cart edits yet) is left out rather than sent as a guess: these
  requests become training data, and a constant pretending to be a signal is worse than none.
"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from payguard.common.schemas import Cents, Country, Currency, Hash, Slug

Decision = Literal["allow", "review", "block"]
NonNegative = Annotated[float, Field(ge=0)]
Count = Annotated[int, Field(ge=0)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RiskOrder(_Model):
    id: UUID
    total_cents: Cents
    card_amount_cents: Cents  # what the card pays: total minus redeemed gift card balance
    currency: Currency
    item_count: Annotated[int, Field(ge=1)]
    max_item_price_cents: Cents
    categories: list[Slug]
    gift_card_cents_bought: Cents
    gift_card_cents_redeemed: Cents
    has_personalization: bool
    promo_code_used: bool


class RiskCart(_Model):
    age_seconds: NonNegative  # from the cart's creation to this payment attempt


class RiskShipping(_Model):
    is_gift: bool
    shipment_count: Count
    ship_countries: list[Country]
    address_hash: Hash | None  # None when nothing ships to an address (e-gift cards only)
    recipient_seen_before_by_user: bool  # an earlier paid order of this user went there
    address_saved_days_ago: NonNegative | None  # None: not in the user's address book
    delivery_date_days_out: NonNegative | None  # None: no chosen date (only flowers have one)


class RiskUser(_Model):
    id_hash: Hash
    account_age_days: NonNegative
    email_domain_type: Literal["free", "disposable", "other"]
    prior_paid_orders: Count
    prior_disputes: Count


class RiskDevice(_Model):
    id_hash: Hash
    ip_hash: Hash | None
    ip_country: Country | None  # None until the store can look IPs up
    user_agent_family: str | None


class RiskCard(_Model):
    # Stripe's card fingerprint, hashed: the same card across accounts. None if Stripe gave none.
    fingerprint_hash: Hash | None
    brand: str
    country: Country | None
    funding: Literal["credit", "debit", "prepaid", "unknown"]


class RiskSession(_Model):
    seconds_on_checkout: NonNegative  # from placing the order to this payment attempt
    logins_last_hour: Count  # successful logins to this account
    address_added_last_day: bool


class RiskRequest(_Model):
    schema_version: Literal[1] = 1
    request_id: UUID
    event_time: AwareDatetime
    order: RiskOrder
    cart: RiskCart
    shipping: RiskShipping
    user: RiskUser
    device: RiskDevice
    card: RiskCard | None  # None when gift card balance pays the whole order
    session: RiskSession


class Reason(_Model):
    """One rule that fired, in words a reviewer can act on."""

    rule: str
    detail: str


class RiskDecision(_Model):
    decision: Decision
    score: Annotated[float, Field(ge=0, le=1)] | None  # None until a model scores (Phase 2)
    rules_fired: list[str]
    reasons: list[Reason]
    model_version: str  # "rules/1" until a model exists; then the MLflow model version
    latency_ms: NonNegative
