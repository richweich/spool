"""The fulfillment simulator against real Postgres, on a clock the test moves by hand. The shop
is the flower tests': signed up, fixed on Friday 2027-01-08 15:00 UTC, peonies and a lamp."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import LAMP, Sql
from fastapi.testclient import TestClient
from test_store_api_auth import csrf_headers
from test_store_api_cart_api import add
from test_store_api_checkout import save_address
from test_store_api_flowers import FRIDAY, GERMANY, PEONIES, checkout, florist
from test_store_api_pay import pay
from test_store_api_webhooks import Clock

from store_api.db import create_engine, create_sessionmaker
from store_api.settings import Settings
from store_api.worker import advance_shipment

__all__ = ["florist"]  # a fixture, imported so pytest finds it here too
pytestmark = pytest.mark.integration

DAY = timedelta(days=1)
MUCH_LATER = FRIDAY + 365 * DAY


def advance(settings: Settings, now: datetime, workers: int = 1) -> int:
    """Run the worker's shipment step at `now` until nothing is due; how many moves it made."""

    async def drain() -> int:
        engine = create_engine(settings)

        async def one_worker() -> int:
            moves = 0
            while await advance_shipment(create_sessionmaker(engine, settings), Clock(now)):
                moves += 1
            return moves

        try:
            return sum(await asyncio.gather(*(one_worker() for _ in range(workers))))
        finally:
            await engine.dispose()

    return asyncio.run(drain())


def order(client: TestClient, *products: Any, day: str | None = None) -> str:
    """Check out these products to Berlin; the order waits for payment."""
    for product in products:
        add(client, product, headers=csrf_headers(client))
    response = checkout(client, save_address(client, GERMANY), day)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def statuses(sql: Sql) -> list[tuple[str, str]]:
    return sql("SELECT kind, status FROM shipments ORDER BY created_at, kind")


def test_a_parcel_is_packed_shipped_and_delivered_on_the_countrys_schedule(
    florist: TestClient, sql: Sql, db_settings: Settings
) -> None:
    pay(florist, order(florist, LAMP))
    shipped, delivered = FRIDAY + DAY, FRIDAY + 7 * DAY  # a day's packing, 6 to Germany

    second = timedelta(seconds=1)
    for now, moves, status in [
        (FRIDAY, 1, "processing"),
        (shipped - second, 0, "processing"),
        (shipped, 1, "shipped"),
        (delivered - second, 0, "shipped"),
        (delivered, 1, "delivered"),
        (MUCH_LATER, 0, "delivered"),
    ]:
        assert (advance(db_settings, now), statuses(sql)) == (moves, [("parcel", status)]), now
    assert sql("SELECT shipped_at, delivered_at, next_move_at FROM shipments") == [
        (shipped, delivered, None)
    ]


def test_flowers_wait_for_their_date_and_arrive_on_it(
    florist: TestClient, sql: Sql, db_settings: Settings
) -> None:
    pay(florist, order(florist, PEONIES, day="2027-01-20"))

    advance(db_settings, datetime(2027, 1, 20, 7, 59, tzinfo=UTC))
    assert statuses(sql) == [("flowers", "processing")]
    advance(db_settings, datetime(2027, 1, 20, 8, tzinfo=UTC))
    assert statuses(sql) == [("flowers", "shipped")]
    advance(db_settings, datetime(2027, 1, 20, 12, tzinfo=UTC))
    assert statuses(sql) == [("flowers", "delivered")]


def test_the_history_is_the_same_when_the_worker_was_down_for_weeks(
    florist: TestClient, sql: Sql, db_settings: Settings
) -> None:
    pay(florist, order(florist, PEONIES, LAMP, day="2027-01-20"))

    assert advance(db_settings, MUCH_LATER) == 6  # three moves each, one worker run

    assert sql("SELECT kind, shipped_at, delivered_at FROM shipments ORDER BY kind") == [
        (
            "flowers",
            datetime(2027, 1, 20, 8, tzinfo=UTC),
            datetime(2027, 1, 20, 12, tzinfo=UTC),
        ),
        ("parcel", FRIDAY + DAY, FRIDAY + 7 * DAY),
    ]


def test_flowers_paid_after_their_date_go_out_at_once(
    florist: TestClient, sql: Sql, db_settings: Settings
) -> None:
    pay(florist, order(florist, PEONIES, day="2027-01-09"))
    late = datetime(2027, 1, 11, 9, tzinfo=UTC)  # e.g. a review (S6) that took the weekend
    sql("UPDATE shipments SET next_move_at = :late", {"late": late})

    advance(db_settings, MUCH_LATER)

    assert sql("SELECT shipped_at, delivered_at FROM shipments") == [
        (late, late + timedelta(hours=4))
    ]


def test_nothing_moves_before_the_order_is_paid(
    florist: TestClient, sql: Sql, db_settings: Settings
) -> None:
    order_id = order(florist, LAMP)
    assert advance(db_settings, MUCH_LATER) == 0
    pay(florist, order_id, "fake_3ds")  # the bank hasn't answered
    assert advance(db_settings, MUCH_LATER) == 0
    assert statuses(sql) == [("parcel", "pending")]


def test_a_declined_orders_shipments_are_canceled(
    florist: TestClient, sql: Sql, db_settings: Settings
) -> None:
    pay(florist, order(florist, PEONIES, LAMP, day="2027-01-20"), "fake_declined")

    assert statuses(sql) == [("flowers", "canceled"), ("parcel", "canceled")]
    assert advance(db_settings, MUCH_LATER) == 0


@pytest.mark.parametrize("card", [None, "fake_unavailable"], ids=["no payment", "with a payment"])
def test_a_replaced_orders_shipments_are_canceled(
    florist: TestClient, sql: Sql, card: str | None
) -> None:
    replaced = order(florist, LAMP)
    if card:
        pay(florist, replaced, card)  # a payment exists: the other way to cancel an order

    newer = order(florist)  # the same cart, checked out again

    assert dict(sql("SELECT order_id::text, status FROM shipments")) == {
        replaced: "canceled",
        newer: "pending",
    }


def test_several_workers_make_each_move_once(
    florist: TestClient, sql: Sql, db_settings: Settings
) -> None:
    for _ in range(4):
        pay(florist, order(florist, LAMP))
    assert advance(db_settings, MUCH_LATER, workers=4) == 4 * 3
    assert statuses(sql) == [("parcel", "delivered")] * 4


@pytest.mark.parametrize("status", ["on_hold", "delivered", "canceled"])
def test_a_shipment_that_isnt_moving_cant_be_due(
    florist: TestClient, sql: Sql, status: str
) -> None:
    order(florist, LAMP)
    with pytest.raises(Exception, match="shipments_due_only_while_moving"):
        sql("UPDATE shipments SET status = :s, next_move_at = now()", {"s": status})
