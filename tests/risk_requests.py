"""Valid risk requests for the decision service tests; each test overrides what it's about."""

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from payguard.common.risk import RiskRequest

NOON = datetime(2027, 2, 11, 12, 0, tzinfo=UTC)


def h(name: str) -> str:
    """A stand-in keyed hash: readable names in tests, valid 64-hex values in requests."""
    return hashlib.sha256(name.encode()).hexdigest()


def make_request(
    *,
    at: datetime = NOON,
    user: str = "user-1",
    device: str = "device-1",
    card: str | None = "card-1",
    address: str | None = "address-1",
    account_age_days: float = 30.0,
    card_amount_cents: int = 5_000,
    gift_card_cents_bought: int = 0,
    request_id: uuid.UUID | None = None,
) -> RiskRequest:
    body: dict[str, Any] = {
        "request_id": str(request_id or uuid.uuid4()),
        "event_time": at.isoformat(),
        "order": {
            "id": str(uuid.uuid4()),
            "total_cents": card_amount_cents,
            "card_amount_cents": card_amount_cents,
            "currency": "USD",
            "item_count": 1,
            "max_item_price_cents": card_amount_cents,
            "categories": ["gift-cards" if gift_card_cents_bought else "distance-lamps"],
            "gift_card_cents_bought": gift_card_cents_bought,
            "gift_card_cents_redeemed": 0,
            "has_personalization": False,
            "promo_code_used": False,
        },
        "cart": {"age_seconds": 60, "items_added": 1, "items_removed": 0, "was_guest_cart": False},
        "shipping": {
            "is_gift": True,
            "shipment_count": 1 if address else 0,
            "ship_countries": ["PH"] if address else [],
            "address_hash": h(address) if address else None,
            "recipient_seen_before_by_user": False,
            "address_saved_days_ago": 0 if address else None,
            "express": False,
            "delivery_date_days_out": 5 if address else None,
        },
        "user": {
            "id_hash": h(user),
            "account_age_days": account_age_days,
            "email_domain_type": "free",
            "prior_paid_orders": 0,
            "prior_disputes": 0,
        },
        "device": {
            "id_hash": h(device),
            "ip_hash": h("ip-1"),
            "ip_country": None,
            "user_agent_family": "Chrome",
        },  # fmt: skip
        "card": (
            {"fingerprint_hash": h(card), "brand": "visa", "country": "US", "funding": "credit"}
            if card
            else None
        ),
        "billing": {"country": "US"},
        "session": {
            "seconds_on_checkout": 30,
            "logins_last_hour": 1,
            "password_changed_last_day": False,
            "address_added_last_day": True,
        },
    }
    return RiskRequest.model_validate(body)
