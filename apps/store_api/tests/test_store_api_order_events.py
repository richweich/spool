"""Orders and payments write their events to the outbox: checkout, /pay, the webhook worker and
canceling an unpaid order. FakeProvider and real Postgres."""

import json
from typing import Any

import pytest
from conftest import LAMP, MUG, Sql
from fastapi.testclient import TestClient
from test_store_api_checkout import apply_promo, checkout, customer, save_address
from test_store_api_disputes import dispute_event
from test_store_api_pay import pay
from test_store_api_webhooks import intent_event, send, work

from payguard.common import schemas as events
from store_api.settings import Settings

__all__ = ["customer"]  # a fixture, imported so pytest finds it here too
pytestmark = pytest.mark.integration


def published(sql: Sql, *prefixes: str) -> list[Any]:
    rows = sql("SELECT key, value FROM outbox_events ORDER BY id")
    parsed = [(key, events.parse_store_event(json.dumps(value))) for key, value in rows]
    return [(key, e) for key, e in parsed if e.event_type.startswith(prefixes)]


def types(sql: Sql) -> list[str]:
    return [e.event_type for _, e in published(sql, "order.", "payment.", "dispute.")]


@pytest.fixture
def order_id(customer: TestClient) -> str:
    """$70 of items (a lamp, two mugs), 25% off, shipped to the Philippines."""
    apply_promo(customer)
    response = checkout(customer, save_address(customer))
    assert response.status_code == 201, response.text
    order: str = response.json()["id"]
    return order


def test_checkout_publishes_the_order_as_it_was_stored(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    [(key, event)] = published(sql, "order.")
    assert isinstance(event, events.OrderCreatedEvent)
    order = event.payload
    [(total, card_amount, shipping)] = sql(
        "SELECT total_cents, card_amount_cents, shipping_cents FROM orders"
    )
    assert (str(order.order_id), order.total_cents, order.card_amount_cents) == (
        order_id,
        total,
        card_amount,
    )
    assert (order.subtotal_cents, order.discount_cents, order.shipping_cents) == (
        7000,
        1750,
        shipping,
    )
    assert (order.currency, order.promo_code_used, order.is_gift) == ("USD", True, False)
    assert {(i.product_id, i.quantity, i.category) for i in order.items} == {
        (LAMP, 1, "distance-lamps"),
        (MUG, 2, "distance-lamps"),
    }
    [(shipment_id, address_hash)] = sql("SELECT id, address_hash FROM shipments")
    [shipment] = order.shipments
    assert (shipment.shipment_id, shipment.address_hash) == (shipment_id, address_hash)
    assert (shipment.kind, shipment.country) == ("parcel", "PH")
    assert {item.shipment_id for item in order.items} == {shipment_id}
    assert key == order.user_id_hash


def test_a_paid_order_publishes_the_authorization_and_the_capture(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    assert pay(customer, order_id).json()["status"] == "paid"

    assert types(sql) == ["order.created", "payment.authorized", "payment.captured"]
    [(_, authorized), (_, captured)] = published(sql, "payment.")
    assert isinstance(authorized, events.PaymentAuthorizedEvent)
    [(payment_id, amount, fingerprint_hash)] = sql(
        "SELECT id, amount_cents, card_fingerprint_hash FROM payments"
    )
    assert (authorized.payload.payment_id, authorized.payload.amount_cents) == (payment_id, amount)
    assert authorized.payload.capture == "automatic"
    card = authorized.payload.card
    assert (card.brand, card.country, card.funding) == ("visa", "US", "credit")
    assert card.fingerprint_hash == fingerprint_hash  # joins with the store's own column
    assert captured.payload == events.PaymentCaptured.model_validate(
        authorized.payload.model_dump(exclude={"capture", "card"})
    )


def test_a_declined_card_publishes_its_decline_code(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    assert pay(customer, order_id, "fake_insufficient_funds").json()["status"] == "declined"

    [(_, declined)] = published(sql, "payment.")
    assert isinstance(declined, events.PaymentDeclinedEvent)
    assert declined.payload.decline_code == "insufficient_funds"  # never shown to the customer
    assert declined.payload.card.country == "PH"  # the fake card's issuing country


def test_3d_secure_publishes_nothing_until_the_bank_answers(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    assert pay(customer, order_id, "fake_3ds").json()["status"] == "requires_action"
    assert types(sql) == ["order.created"]

    [(intent_id,)] = sql("UPDATE payments SET provider = 'stripe' RETURNING provider_payment_id")
    paid = intent_event("evt_paid", "succeeded", intent_id)
    send(customer, paid)
    send(customer, intent_event("evt_paid_again", "succeeded", intent_id))  # a second report
    work(db_settings)

    assert types(sql) == ["order.created", "payment.authorized", "payment.captured"]
    [(_, authorized), _] = published(sql, "payment.")
    assert authorized.payload.card.country == "GB"  # the 3D Secure card


def test_a_failed_3d_secure_publishes_the_decline(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    pay(customer, order_id, "fake_3ds")
    [(intent_id,)] = sql("UPDATE payments SET provider = 'stripe' RETURNING provider_payment_id")
    error = {"last_payment_error": {"code": "payment_intent_authentication_failure"}}
    send(customer, intent_event("evt_failed", "payment_failed", intent_id, **error))
    work(db_settings)

    [(_, declined)] = published(sql, "payment.")
    assert isinstance(declined, events.PaymentDeclinedEvent)
    assert declined.payload.decline_code == "payment_intent_authentication_failure"


def test_replacing_an_order_publishes_its_canceled_payment(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    pay(customer, order_id, "fake_3ds")  # a payment the customer walks away from
    [(address_id,)] = sql("SELECT id::text FROM addresses")
    replacement = checkout(customer, address_id)
    assert replacement.status_code == 201

    assert types(sql) == ["order.created", "payment.canceled", "order.created"]
    [(_, canceled)] = published(sql, "payment.")
    assert str(canceled.payload.order_id) == order_id


def test_a_replaced_order_without_a_payment_publishes_no_payment_event(
    customer: TestClient, order_id: str, sql: Sql
) -> None:
    [(address_id,)] = sql("SELECT id::text FROM addresses")
    assert checkout(customer, address_id).status_code == 201
    assert types(sql) == ["order.created", "order.created"]


def test_a_dispute_is_published_with_the_providers_amount_and_reason(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    pay(customer, order_id)
    [(intent_id,)] = sql("UPDATE payments SET provider = 'stripe' RETURNING provider_payment_id")
    send(customer, dispute_event("evt_dispute", intent_id))
    send(customer, dispute_event("evt_dispute_updated", intent_id, kind="updated"))
    work(db_settings)

    assert types(sql)[-1] == "dispute.created"
    [(_, dispute)] = published(sql, "dispute.")
    assert isinstance(dispute, events.DisputeCreatedEvent)
    assert (dispute.payload.amount_cents, dispute.payload.currency) == (4000, "USD")
    assert (str(dispute.payload.order_id), dispute.payload.reason) == (order_id, "fraudulent")
