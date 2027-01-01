"""Orders nobody came back to pay: the worker ends them after `pay_by` (abandoned.py), with the
FakeProvider the API charged with, and real Postgres."""

import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from test_store_api_checkout import customer
from test_store_api_pay import order_id, pay, provider
from test_store_api_replace_order import again, payments
from test_store_api_webhooks import Clock, intent_event, send, work

from store_api.abandoned import RETRY_AFTER, Ended, end_next_abandoned_order
from store_api.db import create_engine, create_sessionmaker
from store_api.payments import FakeProvider, PaymentProvider
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = ["customer", "order_id"]
pytestmark = pytest.mark.integration

HOUR = timedelta(hours=1)


def sweep(
    settings: Settings, provider: PaymentProvider, now: datetime, *, limit: int = 10
) -> list[Ended]:
    """Run the worker's job until nothing is overdue. Fails instead of looping forever."""

    async def drain() -> list[Ended]:
        engine = create_engine(settings)
        done: list[Ended] = []
        try:
            while ended := await end_next_abandoned_order(
                create_sessionmaker(engine, settings), Clock(now), provider
            ):
                done.append(ended)
                assert len(done) <= limit, "the same order keeps coming back"
        finally:
            await engine.dispose()
        return done

    return asyncio.run(drain())


def outcomes(ended: list[Ended]) -> list[str]:
    return [one.outcome for one in ended]


def deadline(sql: Sql) -> datetime:
    [(pay_by,)] = sql("SELECT pay_by FROM orders")
    assert isinstance(pay_by, datetime)
    return pay_by


def test_an_order_is_ended_at_its_deadline_and_not_before(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    assert sql("SELECT pay_by - created_at FROM orders") == [(HOUR,)]
    due = deadline(sql)
    assert sweep(db_settings, provider(customer), due - timedelta(seconds=1)) == []
    assert payments(sql) == [("pending_payment", None)]

    assert sweep(db_settings, provider(customer), due) == [Ended(uuid.UUID(order_id), "canceled")]

    assert payments(sql) == [("canceled", None)]
    assert sql("SELECT used FROM promo_codes") == [(0,)]
    assert sql("SELECT DISTINCT status FROM shipments") == [("canceled",)]
    assert sql("SELECT count(*) FROM emails") == [(0,)]
    refused = pay(customer, order_id)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "order_canceled")
    # The basket is still there, and can be bought.
    assert pay(customer, again(customer, sql).json()["id"]).json()["status"] == "paid"


def test_an_abandoned_3d_secure_can_never_be_charged_afterwards(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    pay(customer, order_id, "fake_3ds")
    assert outcomes(sweep(db_settings, provider(customer), deadline(sql))) == ["canceled"]

    assert payments(sql) == [("canceled", "canceled")]
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
    with pytest.raises(RuntimeError, match="waiting for 3D Secure"):
        provider(customer).finish_3d_secure(payment_id)


@pytest.mark.parametrize("lost", ["the answer", "the webhook"])
def test_an_order_that_was_charged_after_all_is_paid_instead(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings, lost: str
) -> None:
    if lost == "the answer":
        assert pay(customer, order_id, "fake_lost_answer").status_code == 503
    else:
        pay(customer, order_id, "fake_3ds")
        [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")
        provider(customer).finish_3d_secure(payment_id)

    assert outcomes(sweep(db_settings, provider(customer), deadline(sql))) == ["succeeded"]

    assert payments(sql) == [("paid", "succeeded")]
    assert sql("SELECT captured_at IS NOT NULL FROM payments") == [(True,)]
    assert sql("SELECT status FROM carts") == [("checked_out",)]
    assert sql("SELECT kind FROM emails") == [("order_confirmation",)]
    assert sql("SELECT used FROM promo_codes") == [(1,)]


@pytest.mark.parametrize("status", ["paid", "in_review", "declined"])
def test_an_order_that_isnt_waiting_for_the_customer_is_left_alone(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings, status: str
) -> None:
    sql("UPDATE orders SET status = :status", {"status": status})
    assert sweep(db_settings, provider(customer), deadline(sql) + HOUR) == []
    assert payments(sql) == [(status, None)]


def test_while_the_provider_is_down_nothing_changes_and_it_is_tried_again_later(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    pay(customer, order_id, "fake_3ds")
    due = deadline(sql)
    provider(customer).down = True

    assert outcomes(sweep(db_settings, provider(customer), due)) == ["retry"]  # once, not a loop
    assert payments(sql) == [("requires_action", "requires_action")]
    assert deadline(sql) == due + RETRY_AFTER

    provider(customer).down = False
    assert outcomes(sweep(db_settings, provider(customer), due + RETRY_AFTER)) == ["canceled"]


def test_an_unexpected_failure_undoes_the_order_and_waits_too(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    sql("UPDATE promo_codes SET used = 0")  # giving the use back now breaks a constraint
    due = deadline(sql)
    assert outcomes(sweep(db_settings, provider(customer), due)) == ["retry"]
    assert payments(sql) == [("pending_payment", None)]
    assert deadline(sql) == due + RETRY_AFTER


def test_a_customer_who_is_paying_right_now_is_skipped(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    due = deadline(sql)

    async def paying_and_sweeping() -> Ended | None:
        engine = create_engine(db_settings)
        try:
            async with engine.begin() as paying:  # /pay holds the cart while it charges the card
                await paying.execute(text("SELECT id FROM carts FOR UPDATE"))
                async with asyncio.timeout(5):  # skipped, not waited for
                    return await end_next_abandoned_order(
                        create_sessionmaker(engine, db_settings), Clock(due), provider(customer)
                    )
        finally:
            await engine.dispose()

    assert asyncio.run(paying_and_sweeping()) is None
    assert payments(sql) == [("pending_payment", None)]


def test_an_order_paid_just_before_the_lock_stays_paid(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    """The worker finds the order and locks its cart in one statement, but what it read about the
    order is from the moment the statement started. Here the order is paid right after that."""
    due = deadline(sql)

    async def pay_in_between() -> Ended | None:
        engine = create_engine(db_settings)

        def after(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
            if "FOR UPDATE OF carts" in statement:
                with ThreadPoolExecutor() as other:  # its own event loop and connection
                    other.submit(sql, "UPDATE orders SET status = 'paid'").result()

        event.listen(engine.sync_engine, "after_cursor_execute", after)
        try:
            return await end_next_abandoned_order(
                create_sessionmaker(engine, db_settings), Clock(due), provider(customer)
            )
        finally:
            await engine.dispose()

    assert asyncio.run(pay_in_between()) is None
    assert payments(sql) == [("paid", None)]


def test_a_late_failure_event_for_an_ended_order_needs_nobody(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    pay(customer, order_id, "fake_3ds")
    sweep(db_settings, provider(customer), deadline(sql))
    sql("UPDATE payments SET provider = 'stripe'")
    [(payment_id,)] = sql("SELECT provider_payment_id FROM payments")

    send(customer, intent_event("evt_late", "payment_failed", payment_id))
    assert work(db_settings, Clock(datetime.now(UTC))) == 1

    assert sql("SELECT status, last_error FROM webhook_events") == [("processed", None)]
    assert payments(sql) == [("canceled", "canceled")]


def test_the_workers_own_fake_provider_can_cancel_what_the_api_created(
    customer: TestClient, order_id: str, sql: Sql, db_settings: Settings
) -> None:
    pay(customer, order_id, "fake_3ds")
    assert outcomes(sweep(db_settings, FakeProvider(), deadline(sql))) == ["canceled"]
