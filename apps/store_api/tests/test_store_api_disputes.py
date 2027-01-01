"""Disputes (S4, ADR-0024): the buyer's bank takes the money back, so the gift cards the order
bought are voided and what hasn't shipped stays here. Events come in as signed webhooks and the
worker applies them. Real Postgres, on the flower tests' fixed clock."""

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest
from conftest import LAMP, Sql
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_store_api_checkout import save_address
from test_store_api_emails import FakeMailer
from test_store_api_flowers import FRIDAY, GERMANY, florist
from test_store_api_gift_card_ledger import balance, enter
from test_store_api_gift_cards import (
    CARD_50,
    SAM,
    buy,
    gift_emails,
    put_in_cart,
    shop,
)
from test_store_api_gift_cards import checkout as checkout_cart
from test_store_api_pay import pay
from test_store_api_redemption import (
    address,
    card_id,
    checkout,
    code,
    entries,
    pay_without_card,
    sam,
)
from test_store_api_webhooks import Clock, intent_event, send, work

from store_api.db import create_engine, create_sessionmaker
from store_api.gift_card_ledger import release, reserve
from store_api.settings import Settings

# Fixtures, imported so pytest finds them here too.
__all__ = ["address", "card_id", "code", "florist", "sam", "shop"]
pytestmark = pytest.mark.integration

NOW = Clock(FRIDAY)


def dispute_event(
    event_id: str, intent_id: str | None, status: str = "needs_response", kind: str = "created"
) -> dict[str, Any]:
    return {
        "id": event_id,
        "object": "event",
        "type": f"charge.dispute.{kind}",
        "data": {
            "object": {
                "id": "du_1",
                "object": "dispute",
                "status": status,
                "amount": 4000,  # Stripe: the disputed amount, in cents
                "currency": "usd",
                "reason": "fraudulent",
                "payment_intent": intent_id,
            }
        },
    }


def stripe_payment(sql: Sql, order_id: str) -> str:
    """The order's payment, from now on as if Stripe had made it."""
    [(intent_id,)] = sql(
        "UPDATE payments SET provider = 'stripe' WHERE order_id = :id"
        " RETURNING provider_payment_id",
        {"id": order_id},
    )
    return str(intent_id)


@pytest.fixture
def intent(code: str, sql: Sql) -> str:
    """The payment that bought the $50 card."""
    [(order_id,)] = sql("SELECT order_id FROM gift_cards")
    return stripe_payment(sql, str(order_id))


def order_status(sql: Sql, intent_id: str) -> str:
    [(status,)] = sql(
        "SELECT o.status FROM orders o JOIN payments p ON p.order_id = o.id"
        " WHERE p.provider_payment_id = :id",
        {"id": intent_id},
    )
    return str(status)


def events(sql: Sql) -> list[tuple[str, str]]:
    return sql("SELECT provider_event_id, status FROM webhook_events ORDER BY received_at, id")


def test_a_dispute_voids_what_is_left_of_the_cards_it_bought(
    intent: str,
    sam: TestClient,
    address: str,
    code: str,
    card_id: uuid.UUID,
    sql: Sql,
    db_settings: Settings,
) -> None:
    sql("UPDATE products SET price_cents = 1200 WHERE slug = 'lamp'")  # $30 with shipping
    sams_order = checkout(sam, address, code).json()["id"]
    assert pay_without_card(sam, sams_order).json()["status"] == "paid"

    send(sam, dispute_event("evt_1", intent))
    assert work(db_settings, NOW) == 1

    assert order_status(sql, intent) == "disputed"
    assert entries(sql)[-1] == ("void", -2000)
    assert balance(db_settings, card_id) == 0
    # What Sam already bought with it is Sam's: that payment isn't the one in dispute.
    assert sql("SELECT status FROM orders WHERE id = :id", {"id": sams_order}) == [("paid",)]


def test_a_card_that_is_used_up_doesnt_protect_the_others(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50, CARD_50)
    intent_id = stripe_payment(sql, buy(shop))
    gift_emails(db_settings, FakeMailer(), FRIDAY)
    first, second = (card for (card,) in sql("SELECT id FROM gift_cards ORDER BY id"))
    enter(sql, first, "spend", -5000)

    send(shop, dispute_event("evt_1", intent_id))
    work(db_settings, NOW)
    assert events(sql) == [("evt_1", "processed")]
    assert (balance(db_settings, first), balance(db_settings, second)) == (0, 0)


def test_a_card_not_sent_yet_never_goes_out(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50, CARD_50)
    intent_id = stripe_payment(sql, buy(shop, send_on="2027-02-14"))

    send(shop, dispute_event("evt_1", intent_id))
    work(db_settings, NOW)

    assert sql("SELECT DISTINCT status FROM gift_cards") == [("canceled",)]
    assert gift_emails(db_settings, FakeMailer(), FRIDAY.replace(month=2, day=14)) == []


@pytest.mark.parametrize(
    "status",
    ["warning_needs_response", "warning_under_review", "warning_closed", "won", "prevented"],
)
def test_an_inquiry_or_a_dispute_that_costs_nothing_changes_nothing(
    intent: str, status: str, shop: TestClient, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    send(shop, dispute_event("evt_1", intent, status))
    work(db_settings, NOW)
    assert order_status(sql, intent) == "paid"
    assert balance(db_settings, card_id) == 5000
    assert events(sql) == [("evt_1", "processed")]


@pytest.mark.parametrize("kind", ["updated", "funds_withdrawn"])
def test_an_inquiry_that_becomes_a_dispute_counts(
    intent: str, kind: str, shop: TestClient, card_id: uuid.UUID, sql: Sql, db_settings: Settings
) -> None:
    send(shop, dispute_event("evt_1", intent, "warning_needs_response"))
    send(shop, dispute_event("evt_2", intent, "needs_response", kind))
    work(db_settings, NOW)
    assert order_status(sql, intent) == "disputed"
    assert balance(db_settings, card_id) == 0


def test_everything_stripe_says_about_a_dispute_counts_once(
    intent: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    for number, (status, kind) in enumerate(
        [
            ("needs_response", "funds_withdrawn"),  # not in order
            ("needs_response", "created"),
            ("lost", "updated"),
        ]
    ):
        send(shop, dispute_event(f"evt_{number}", intent, status, kind))
    # The payment's own event, later than all of them: no contradiction, it was paid.
    send(shop, intent_event("evt_paid", "succeeded", intent))
    work(db_settings, NOW)

    assert {status for _, status in events(sql)} == {"processed"}
    assert order_status(sql, intent) == "disputed"
    assert entries(sql) == [("void", -5000)]


def test_a_dispute_that_overtakes_its_payment_waits_for_it(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, CARD_50)
    order_id = checkout_cart(shop, gift_cards=SAM).json()["id"]
    assert pay(shop, order_id, "fake_3ds").json()["status"] == "requires_action"
    intent_id = stripe_payment(sql, order_id)

    send(shop, dispute_event("evt_dispute", intent_id))
    work(db_settings, NOW)
    assert events(sql) == [("evt_dispute", "pending")]
    assert order_status(sql, intent_id) == "requires_action"

    send(shop, intent_event("evt_paid", "succeeded", intent_id))
    work(db_settings, Clock(FRIDAY + timedelta(minutes=1)))
    assert {status for _, status in events(sql)} == {"processed"}
    assert order_status(sql, intent_id) == "disputed"
    assert sql("SELECT status FROM gift_cards") == [("canceled",)]


@pytest.mark.parametrize(("before", "after"), [("processing", "canceled"), ("shipped", "shipped")])
def test_a_box_that_hasnt_left_stays_here(
    before: str, after: str, shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    put_in_cart(shop, LAMP)
    order_id = checkout_cart(shop, save_address(shop, GERMANY)).json()["id"]
    assert pay(shop, order_id).json()["status"] == "paid"
    sql("UPDATE shipments SET status = :status", {"status": before})

    send(shop, dispute_event("evt_1", stripe_payment(sql, order_id)))
    work(db_settings, NOW)
    assert sql("SELECT status FROM shipments") == [(after,)]


def test_a_dispute_survives_a_deadlock_with_a_customer_swapping_its_cards(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> None:
    """The customer's checkout gives money back to the second card and wants the first; the void
    has the first and wants the second. Postgres ends one of them. Whoever that is, the event
    is applied in the end and both cards are worth nothing."""
    put_in_cart(shop, CARD_50, CARD_50)
    order_id = buy(shop)
    gift_emails(db_settings, FakeMailer(), FRIDAY)
    intent_id = stripe_payment(sql, order_id)
    first, second = (card for (card,) in sql("SELECT id FROM gift_cards ORDER BY id"))
    order = uuid.UUID(order_id)
    send(shop, dispute_event("evt_1", intent_id))

    async def race() -> None:
        engine = create_engine(db_settings)
        sessions = create_sessionmaker(engine, db_settings)
        try:
            async with sessions() as db:
                await reserve(db, second, order, 2000, FRIDAY)
                await db.commit()
            async with sessions() as db, engine.connect() as watcher:
                await release(db, order, FRIDAY)
                await db.flush()
                working = asyncio.create_task(asyncio.to_thread(work, db_settings, NOW))
                waiting = "SELECT count(*) FROM pg_locks WHERE NOT granted"
                async with asyncio.timeout(20):
                    while not await watcher.scalar(text(waiting)):
                        assert not working.done(), "the void didn't wait for the second card"
                        await asyncio.sleep(0.02)
                try:
                    await reserve(db, first, order, 2000, FRIDAY)
                    await db.commit()
                except DBAPIError as error:  # Postgres ended this one
                    await db.rollback()
                    if "deadlock" not in str(error):
                        raise
                await working
        finally:
            await engine.dispose()

    asyncio.run(race())
    work(db_settings, Clock(FRIDAY + timedelta(minutes=1)))  # its retry, if it was the one ended
    assert events(sql) == [("evt_1", "processed")]
    assert (balance(db_settings, first), balance(db_settings, second)) == (0, 0)
