"""Shipments write their events to the outbox: released when the order is paid, shipped and
delivered by the worker at the time each move was due (ADR-0020), canceled with their order.
The shop is the flower tests': fixed on Friday 2027-01-08 15:00 UTC."""

import json
from datetime import timedelta
from typing import Any

import pytest
from conftest import LAMP, Sql
from fastapi.testclient import TestClient
from test_store_api_flowers import FRIDAY, PEONIES, florist
from test_store_api_fulfillment import MUCH_LATER, advance, order
from test_store_api_pay import pay

from payguard.common import schemas as events
from store_api.settings import Settings

__all__ = ["florist"]  # a fixture, imported so pytest finds it here too
pytestmark = pytest.mark.integration

DAY = timedelta(days=1)


def shipment_events(sql: Sql) -> list[Any]:
    rows = sql("SELECT key, value FROM outbox_events ORDER BY id")
    parsed = [(key, events.parse_store_event(json.dumps(value))) for key, value in rows]
    return [(key, e) for key, e in parsed if e.event_type.startswith("shipment.")]


def timeline(sql: Sql) -> list[tuple[str, str, Any]]:
    return [(e.event_type, e.payload.kind, e.event_time) for _, e in shipment_events(sql)]


def test_a_parcel_is_published_at_the_times_its_moves_were_due(
    florist: TestClient, sql: Sql, db_settings: Settings
) -> None:
    pay(florist, order(florist, LAMP))
    advance(db_settings, MUCH_LATER)  # the worker was away for a year: the dates don't change

    assert timeline(sql) == [
        ("shipment.released", "parcel", FRIDAY),
        ("shipment.shipped", "parcel", FRIDAY + DAY),  # a day's packing
        ("shipment.delivered", "parcel", FRIDAY + 7 * DAY),  # 6 days to Germany
    ]
    [(shipment_id, order_id)] = sql("SELECT id, order_id FROM shipments")
    keys = {key for key, _ in shipment_events(sql)}
    [(_, first), *_] = shipment_events(sql)
    assert (first.payload.shipment_id, first.payload.order_id) == (shipment_id, order_id)
    assert keys == {first.payload.user_id_hash}


def test_flowers_and_a_parcel_are_two_shipments(
    florist: TestClient, sql: Sql, db_settings: Settings
) -> None:
    pay(florist, order(florist, LAMP, PEONIES, day="2027-01-12"))
    released = [e for _, e in shipment_events(sql) if e.event_type == "shipment.released"]
    assert sorted(e.payload.kind for e in released) == ["flowers", "parcel"]
    assert len({e.payload.shipment_id for e in released}) == 2


def test_a_declined_order_publishes_its_canceled_shipments(florist: TestClient, sql: Sql) -> None:
    pay(florist, order(florist, LAMP), "fake_declined")
    assert timeline(sql) == [("shipment.canceled", "parcel", FRIDAY)]
