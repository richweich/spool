"""The `store.events` contract: every event round-trips, and the rules in schemas.py hold."""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import TypeAdapter, ValidationError

from payguard.common.schemas import (
    BlocklistChangedEvent,
    LoginAttempt,
    OrderCreatedEvent,
    StoreEvent,
    UserLoggedIn,
    blocklist_key,
    parse_blocklist_event,
    parse_store_event,
    partition_key,
    serialize_store_event,
)

H = "a" * 64  # a well-formed hash
ACTOR = {"device_id_hash": "b" * 64, "ip_hash": None}
ORDER, PAYMENT, CARD_ID = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
SHIPMENT = {"shipment_id": str(uuid.uuid4()), "order_id": ORDER, "user_id_hash": H,
            "kind": "parcel"}  # fmt: skip
CARD = {"brand": "visa", "country": "US", "funding": "prepaid", "fingerprint_hash": H}
MONEY = {"order_id": ORDER, "payment_id": PAYMENT, "user_id_hash": H, "amount_cents": 4200,
         "currency": "USD"}  # fmt: skip

# One valid payload per event type and version.
PAYLOADS: dict[str, dict[str, Any]] = {
    "user.signed_up/1": {"user_id_hash": H, "email_hash": H, "success": True,
                         "failure_reason": None, "actor": ACTOR},
    "user.logged_in/1": {"user_id_hash": None, "email_hash": H, "success": False,
                         "failure_reason": "unknown_email", "actor": ACTOR},
    "user.password_changed/1": {"user_id_hash": H, "actor": ACTOR},
    "address.added/1": {"user_id_hash": H, "address_id": str(uuid.uuid4()), "address_hash": H,
                        "country": "PH", "actor": ACTOR},
    "cart.item_added/1": {"cart_id": str(uuid.uuid4()), "user_id_hash": None,
                          "product_id": str(uuid.uuid4()), "category": "distance-lamps",
                          "quantity": 2, "unit_price_cents": 8900, "personalized": True,
                          "actor": ACTOR},
    "cart.item_removed/1": {"cart_id": str(uuid.uuid4()), "user_id_hash": H,
                            "product_id": str(uuid.uuid4()), "quantity": 1, "actor": ACTOR},
    "cart.merged/1": {"from_cart_id": str(uuid.uuid4()), "into_cart_id": str(uuid.uuid4()),
                      "user_id_hash": H, "item_count": 3, "actor": ACTOR},
    "order.created/1": {
        "order_id": ORDER, "cart_id": str(uuid.uuid4()), "user_id_hash": H, "currency": "USD",
        "subtotal_cents": 10000, "shipping_cents": 1500, "discount_cents": 1000,
        "gift_card_cents": 2500, "total_cents": 10500, "card_amount_cents": 8000,
        "promo_code_used": True, "is_gift": True,
        "items": [
            {"product_id": str(uuid.uuid4()), "category": "flowers", "quantity": 1,
             "unit_price_cents": 5000, "personalized": False,
             "shipment_id": SHIPMENT["shipment_id"]},
            {"product_id": str(uuid.uuid4()), "category": "gift-cards", "quantity": 1,
             "unit_price_cents": 5000, "personalized": False, "shipment_id": None},
        ],
        "shipments": [{"shipment_id": SHIPMENT["shipment_id"], "kind": "flowers",
                       "country": "PH", "address_hash": H, "is_gift": True,
                       "delivery_date": "2027-02-14"}],
        "actor": ACTOR,
    },
    "risk.decided/1": {"order_id": ORDER, "user_id_hash": H, "decision": "review", "score": None,
                       "rules_fired": ["new_account_high_value_gift"], "model_version": None,
                       "latency_ms": 12, "fallback_used": False},
    "payment.authorized/1": {**MONEY, "capture": "manual", "card": CARD},
    "payment.captured/1": MONEY,
    "payment.declined/1": {**MONEY, "card": CARD, "decline_code": "stolen_card"},
    "payment.canceled/1": MONEY,
    "payment.refunded/1": {**MONEY, "full": True},
    "review.decided/1": {"order_id": ORDER, "user_id_hash": H, "decision": "approve",
                         "reviewer_id_hash": H},
    "dispute.created/1": {**MONEY, "reason": "fraudulent"},
    "shipment.released/1": SHIPMENT,
    "shipment.shipped/1": SHIPMENT,
    "shipment.delivered/1": SHIPMENT,
    "shipment.canceled/1": SHIPMENT,
    "gift_card.issued/1": {"gift_card_id": CARD_ID, "order_id": ORDER, "user_id_hash": H,
                           "amount_cents": 5000, "recipient_email_hash": H},
    "gift_card.balance_checked/1": {"source": "balance", "gift_card_id": None,
                                    "user_id_hash": None, "actor": ACTOR},
    "gift_card.redeemed/1": {"gift_card_id": CARD_ID, "order_id": ORDER, "user_id_hash": H,
                             "amount_cents": 2500},
    "gift_card.voided/1": {"gift_card_id": CARD_ID, "user_id_hash": H, "amount_cents": 0,
                           "reason": "dispute"},
}  # fmt: skip

STORE_EVENT: TypeAdapter[StoreEvent] = TypeAdapter(StoreEvent)
EVENT_TIME = datetime(2027, 2, 11, 18, 22, 5, tzinfo=UTC)


def envelope(tag: str, **overrides: Any) -> dict[str, Any]:
    event_type, version = tag.split("/")
    message = {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "schema_version": int(version),
        "event_time": EVENT_TIME.isoformat(),
        "payload": PAYLOADS[tag],
    }
    return message | overrides


def build(message: dict[str, Any]) -> StoreEvent:
    """How the producer side validates: strict, unknown fields are errors."""
    return STORE_EVENT.validate_python(message)


@pytest.mark.parametrize("tag", PAYLOADS)
def test_every_event_round_trips(tag: str) -> None:
    event = build(envelope(tag))
    wire = serialize_store_event(event)
    assert parse_store_event(wire) == event
    assert f"{event.event_type}/{event.schema_version}" == tag


def test_every_event_in_the_storefront_doc_has_a_schema() -> None:
    doc = (Path(__file__).parents[1] / "docs" / "STOREFRONT.md").read_text()
    section = doc.split("## 9. Events", 1)[1].split("\n## ", 1)[0]
    store_events, blocklist = section.split("\n### The blocklist", 1)
    documented = set(re.findall(r"`([a-z_]+\.[a-z_]+)`", store_events)) - {"store.events"}
    modeled = {tag.split("/")[0] for tag in PAYLOADS}
    assert documented == modeled
    assert "`blocklist.changed`" in blocklist and "`store.blocklist`" in blocklist
    assert len(get_args(get_args(StoreEvent)[0])) == len(PAYLOADS)


def test_producer_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        build(envelope("payment.captured/1", payload={**MONEY, "amout_cents": 1}))


def test_consumer_ignores_fields_added_later() -> None:
    message = envelope("payment.captured/1", payload={**MONEY, "new_optional_field": "x"})
    message["added_to_envelope"] = 1
    event = parse_store_event(json.dumps(message))
    assert event.payload == build(envelope("payment.captured/1")).payload


@pytest.mark.parametrize(
    "overrides",
    [
        {"schema_version": 2},  # a version this code doesn't know
        {"schema_version": "1"},  # a version must be a number
        {"event_type": "order.teleported"},
        {"event_type": None},
    ],
)
def test_unknown_type_or_version_goes_to_the_dead_letter_topic(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse_store_event(json.dumps(envelope("order.created/1", **overrides)))


def test_raw_identifiers_are_refused_where_a_hash_belongs() -> None:
    payload = PAYLOADS["user.logged_in/1"] | {"email_hash": "someone@example.com"}
    with pytest.raises(ValidationError, match="email_hash"):
        build(envelope("user.logged_in/1", payload=payload))


@pytest.mark.parametrize(("success", "reason"), [(True, "wrong_password"), (False, None)])
def test_failure_reason_is_set_exactly_when_the_attempt_failed(
    success: bool, reason: str | None
) -> None:
    with pytest.raises(ValidationError, match="failure_reason"):
        LoginAttempt.model_validate(
            PAYLOADS["user.logged_in/1"] | {"success": success, "failure_reason": reason}
        )


@pytest.mark.parametrize(
    "change",
    [
        {"total_cents": 10499},
        {"card_amount_cents": 10500},
        {"items": [PAYLOADS["order.created/1"]["items"][0] | {"shipment_id": str(uuid.uuid4())}]},
        {"items": []},
    ],
)
def test_order_amounts_and_shipments_must_add_up(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        build(envelope("order.created/1", payload=PAYLOADS["order.created/1"] | change))


def test_only_a_person_approves_a_review_the_deadline_only_rejects() -> None:
    expired = PAYLOADS["review.decided/1"] | {"decision": "reject", "reviewer_id_hash": None}
    build(envelope("review.decided/1", payload=expired))
    with pytest.raises(ValidationError, match="reviewer"):
        build(envelope("review.decided/1", payload=expired | {"decision": "approve"}))


def test_event_time_must_carry_a_timezone_and_is_stored_in_utc() -> None:
    manila = timezone(timedelta(hours=8))
    event = build(envelope("user.logged_in/1", event_time=EVENT_TIME.astimezone(manila)))
    assert event.event_time == EVENT_TIME
    assert event.event_time.tzinfo == UTC
    with pytest.raises(ValidationError, match="timezone"):
        build(envelope("user.logged_in/1", event_time="2027-02-11T18:22:05"))


def test_the_producer_gets_type_and_version_by_default() -> None:
    event = UserLoggedIn(
        event_id=uuid.uuid4(),
        event_time=EVENT_TIME,
        payload=LoginAttempt.model_validate(PAYLOADS["user.logged_in/1"]),
    )
    wire = json.loads(serialize_store_event(event))
    assert (wire["event_type"], wire["schema_version"]) == ("user.logged_in", 1)
    assert isinstance(parse_store_event(serialize_store_event(event)), UserLoggedIn)


def test_events_cannot_be_changed_after_they_are_built() -> None:
    event = build(envelope("order.created/1"))
    assert isinstance(event, OrderCreatedEvent)
    with pytest.raises(ValidationError, match="frozen"):
        event.payload.total_cents = 1


@pytest.mark.parametrize("tag", PAYLOADS)
def test_every_event_has_a_partition_key(tag: str) -> None:
    event = build(envelope(tag))
    user = PAYLOADS[tag]["user_id_hash"]
    assert partition_key(event) == (user or ACTOR["device_id_hash"])


BLOCKED = {"entry_id": str(uuid.uuid4()), "kind": "card", "value_hash": H, "blocked": True,
           "order_id": ORDER}  # fmt: skip


def test_a_blocklist_change_round_trips_keyed_by_what_it_blocks() -> None:
    event = BlocklistChangedEvent.model_validate(
        {"event_id": str(uuid.uuid4()), "event_time": EVENT_TIME.isoformat(), "payload": BLOCKED}
    )
    assert parse_blocklist_event(event.model_dump_json()) == event
    assert blocklist_key(event) == f"card:{H}"  # not the entry: a new entry replaces a removal


@pytest.mark.parametrize("change", [{"kind": "email"}, {"value_hash": "4242424242424242"}])
def test_a_blocklist_change_blocks_only_known_kinds_of_hashes(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        BlocklistChangedEvent.model_validate(
            {
                "event_id": str(uuid.uuid4()),
                "event_time": EVENT_TIME.isoformat(),
                "payload": BLOCKED | change,
            }  # fmt: skip
        )
