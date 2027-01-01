"""The event schemas (payguard.common.schemas) agree with the store's own database values.

The store's CHECK constraints and the event contract list the same values twice. If one changes
without the other, the store would build events that fail validation, or send values consumers
don't know. No database needed."""

from typing import Any, Literal, get_args, get_origin

from pydantic import BaseModel

from payguard.common import schemas
from store_api import catalog, models


def allowed(model: type[BaseModel], field: str) -> set[Any]:
    """The values of a Literal field (optional or not), None left out."""
    return literal_values(model.model_fields[field].annotation)


def literal_values(annotation: Any) -> set[Any]:
    if get_origin(annotation) is Literal:
        return set(get_args(annotation))
    return {value for arg in get_args(annotation) for value in literal_values(arg)}


def test_login_and_signup_failure_reasons_match_login_events() -> None:
    reasons = allowed(schemas.LoginAttempt, "failure_reason") | allowed(
        schemas.SignupAttempt, "failure_reason"
    )
    assert reasons == set(models.LOGIN_FAILURE_REASONS)


def test_shipment_kinds_match() -> None:
    assert allowed(schemas.ShipmentMoved, "kind") == set(models.SHIPMENT_KINDS)
    assert allowed(schemas.OrderShipment, "kind") == set(models.SHIPMENT_KINDS)


def test_gift_card_lookup_sources_match() -> None:
    assert allowed(schemas.GiftCardBalanceChecked, "source") == set(models.GIFT_CARD_LOOKUP_SOURCES)


def test_every_category_slug_is_a_valid_event_category() -> None:
    for slug in catalog.CATEGORY_SLUGS:
        schemas.OrderItem.model_validate(
            {
                "product_id": "00000000-0000-0000-0000-000000000001",
                "category": slug,
                "quantity": 1,
                "unit_price_cents": 100,
                "personalized": False,
                "shipment_id": None,
            }
        )
