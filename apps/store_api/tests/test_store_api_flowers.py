"""Flowers: their own delivery on a chosen date, by a local florist (ADR-0019), against real
Postgres. The clock is fixed on Friday 2027-01-08, so "tomorrow" is a Saturday and the day after
a Sunday. The date rules themselves are unit-tested in test_store_api_unit.py.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pytest
from conftest import LAMP, Sql
from fastapi.testclient import TestClient
from test_store_api_addresses import ROSE_ST
from test_store_api_auth import csrf_headers, signup
from test_store_api_cart_api import add
from test_store_api_checkout import save_address
from test_store_api_emails import FakeMailer, body, send_emails
from test_store_api_pay import pay
from test_store_api_webhooks import Clock

from store_api.app import create_app
from store_api.settings import Settings

pytestmark = pytest.mark.integration

PEONIES = uuid.UUID("00000000-0000-0000-0000-0000000000f1")
FRIDAY = datetime(2027, 1, 8, 15, 0, tzinfo=UTC)
GERMANY = {**ROSE_ST, "city": "Berlin", "region": None, "postal_code": "10119", "country": "DE"}
US = {**ROSE_ST, "city": "Boston", "region": "MA", "postal_code": "02108", "country": "US"}


class FixedClock:
    def now(self) -> datetime:
        return FRIDAY


@pytest.fixture
def florist(clean_state: Settings, sql: Sql) -> Iterator[TestClient]:
    """Signed up, on the fixed clock, with $68 peonies and a $40 lamp in the shop."""
    for product_id, slug, category, fulfillment, price in [
        (PEONIES, "peonies", "flowers", "flowers", 6800),
        (LAMP, "lamp", "distance-lamps", "ship", 4000),
    ]:
        sql(
            "INSERT INTO products (id, slug, title, description, category, price_cents,"
            " fulfillment, image) VALUES (:id, :slug, :slug, 'x', :category, :price,"
            " :fulfillment, '/x.svg')",
            {
                "id": product_id,
                "slug": slug,
                "category": category,
                "price": price,
                "fulfillment": fulfillment,
            },
        )
    with TestClient(create_app(clean_state, clock=FixedClock())) as client:
        signup(client)
        yield client


def quote(client: TestClient, address_id: str) -> Any:
    response = client.post(
        "/api/cart/quote", json={"address_id": address_id}, headers=csrf_headers(client)
    )
    assert response.status_code == 200, response.text
    return response.json()


def checkout(client: TestClient, address_id: str, delivery_date: str | None) -> Any:
    request = {
        "address_id": address_id,
        "expected_total_cents": quote(client, address_id)["total_cents"],
        "delivery_date": delivery_date,
    }
    return client.post("/api/cart/checkout", json=request, headers=csrf_headers(client))


def shipments(sql: Sql) -> list[tuple[str, date | None, int, list[str]]]:
    rows = sql(
        "SELECT s.kind, s.delivery_date, s.shipping_cents,"
        " array_agg(p.slug ORDER BY p.slug) FROM shipments s"
        " JOIN order_items i ON i.shipment_id = s.id JOIN products p ON p.id = i.product_id"
        " GROUP BY s.id ORDER BY s.kind DESC"
    )
    return [(kind, day, cents, list(slugs)) for kind, day, cents, slugs in rows]


def test_flowers_alone_are_one_dated_delivery(florist: TestClient, sql: Sql) -> None:
    add(florist, PEONIES, headers=csrf_headers(florist))
    address_id = save_address(florist, GERMANY)

    shown = quote(florist, address_id)
    assert (shown["deliveries"], shown["shipping_cents"], shown["total_cents"]) == (1, 1800, 8600)
    # Saturday is the earliest (Germany: next day); Sundays are closed there.
    assert shown["flower_window"] == {
        "earliest": "2027-01-09",
        "latest": "2027-03-09",
        "delivers_on_sundays": False,
    }

    order = checkout(florist, address_id, "2027-01-09")
    assert order.status_code == 201, order.text
    assert order.json()["delivery_date"] == "2027-01-09"
    assert shipments(sql) == [("flowers", date(2027, 1, 9), 1800, ["peonies"])]


def test_a_mixed_cart_is_two_deliveries_and_pays_shipping_twice(
    florist: TestClient, sql: Sql
) -> None:
    add(florist, PEONIES, headers=csrf_headers(florist))
    add(florist, LAMP, headers=csrf_headers(florist))
    address_id = save_address(florist, GERMANY)

    shown = quote(florist, address_id)
    # $68 + $40 + 2 x $18 to Europe: two deliveries really cost more (ADR-0019).
    assert (shown["deliveries"], shown["shipping_cents"], shown["total_cents"]) == (2, 3600, 14400)

    order_id = checkout(florist, address_id, "2027-01-12").json()["id"]
    assert shipments(sql) == [
        ("parcel", None, 1800, ["lamp"]),
        ("flowers", date(2027, 1, 12), 1800, ["peonies"]),
    ]
    assert sql("SELECT shipping_cents, total_cents FROM orders") == [(3600, 14400)]
    detail = florist.get(f"/api/orders/{order_id}").json()
    assert sorted((s["kind"], s["delivery_date"]) for s in detail["shipments"]) == [
        ("flowers", "2027-01-12"),
        ("parcel", None),
    ]


def test_without_flowers_there_is_no_date_to_pick(florist: TestClient, sql: Sql) -> None:
    add(florist, LAMP, headers=csrf_headers(florist))
    address_id = save_address(florist, GERMANY)
    assert quote(florist, address_id)["flower_window"] is None

    refused = checkout(florist, address_id, "2027-01-12")
    assert refused.status_code == 400
    assert refused.json()["error"]["message"] == "Only flowers have a delivery date."
    assert checkout(florist, address_id, None).status_code == 201


@pytest.mark.parametrize(
    ("address", "day", "reason"),
    [
        (GERMANY, None, "Choose a delivery date for your flowers."),
        (GERMANY, "2027-01-08", "The earliest delivery date is Saturday, January 9."),
        (GERMANY, "2027-01-10", "Florists in Germany don't deliver on Sundays. Pick another day."),
        (
            GERMANY,
            "2027-03-10",
            "We can deliver up to 60 days ahead, until Tuesday, March 9.",
        ),
    ],
    ids=["missing", "too-soon", "sunday", "too-far"],
)
def test_a_day_the_florist_cant_deliver_is_refused_with_the_reason(
    florist: TestClient, sql: Sql, address: dict[str, Any], day: str | None, reason: str
) -> None:
    add(florist, PEONIES, headers=csrf_headers(florist))
    refused = checkout(florist, save_address(florist, address), day)

    assert refused.status_code == 400
    assert refused.json()["error"] == {"code": "delivery_date_invalid", "message": reason}
    assert sql("SELECT count(*) FROM orders") == [(0,)]
    assert sql("SELECT used FROM promo_codes") == []


def test_us_florists_deliver_on_sundays(florist: TestClient) -> None:
    add(florist, PEONIES, headers=csrf_headers(florist))
    assert checkout(florist, save_address(florist, US), "2027-01-10").status_code == 201


def test_only_flowers_have_a_date_in_the_database(florist: TestClient, sql: Sql) -> None:
    add(florist, LAMP, headers=csrf_headers(florist))
    checkout(florist, save_address(florist, GERMANY), None)
    with pytest.raises(Exception, match="shipments_delivery_date_only_for_flowers"):
        sql("UPDATE shipments SET delivery_date = '2027-01-12'")
    with pytest.raises(Exception, match="shipments_delivery_date_only_for_flowers"):
        sql("UPDATE shipments SET kind = 'flowers'")


def test_the_email_shows_the_address_once_and_the_flowers_day(
    florist: TestClient, db_settings: Settings
) -> None:
    add(florist, PEONIES, headers=csrf_headers(florist))
    add(florist, LAMP, headers=csrf_headers(florist))
    order_id = checkout(florist, save_address(florist, GERMANY), "2027-01-12").json()["id"]
    assert pay(florist, order_id).json()["status"] == "paid"

    mailer = FakeMailer()
    send_emails(db_settings, mailer, Clock(FRIDAY))  # queued at the fixed clock's time
    text = body(mailer.sent[0], "plain")
    assert text.count("Shipping to:") == 1
    assert "Flowers arrive on Tuesday, January 12, 2027." in text
    assert "Flowers arrive on Tuesday, January 12, 2027." in body(mailer.sent[0], "html")
