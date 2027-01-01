"""Reserving gift card money (S4), above all from two orders at the same moment. Real Postgres:
a race between two transactions can't be tested with a fake database."""

import asyncio
import uuid
from typing import Literal

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_emails import FakeMailer, send_emails
from test_store_api_flowers import FRIDAY, florist
from test_store_api_gift_card_ledger import balance
from test_store_api_gift_cards import CARD_50, buy, put_in_cart, shop
from test_store_api_webhooks import Clock

from store_api.db import create_engine, create_sessionmaker
from store_api.gift_card_ledger import NotEnoughBalance, reserve
from store_api.settings import Settings

__all__ = ["florist", "shop"]  # fixtures, imported so pytest finds them here too
pytestmark = pytest.mark.integration

Outcome = Literal["reserved", "refused"]


@pytest.fixture
def card_and_orders(
    shop: TestClient, sql: Sql, db_settings: Settings
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """An issued $50 card, and two orders that could use it."""
    orders = []
    for _ in range(2):
        put_in_cart(shop, CARD_50)
        orders.append(uuid.UUID(buy(shop)))
    send_emails(db_settings, FakeMailer(), Clock(FRIDAY))
    [(card_id,)] = sql("SELECT id FROM gift_cards WHERE order_id = :id", {"id": orders[0]})
    return card_id, orders


def reserve_at_once(
    settings: Settings, card_id: uuid.UUID, orders: list[uuid.UUID], amount_cents: int
) -> list[Outcome]:
    """One transaction per order, all starting at the same instant; what happened to each."""

    async def race() -> list[Outcome]:
        engine = create_engine(settings)
        start = asyncio.Barrier(len(orders))

        async def one(order_id: uuid.UUID) -> Outcome:
            async with create_sessionmaker(engine, settings)() as db:
                await db.connection()  # connect first, so nobody gets a head start
                await start.wait()
                try:
                    await reserve(db, card_id, order_id, amount_cents, FRIDAY)
                except NotEnoughBalance:
                    return "refused"
                await db.commit()
                return "reserved"

        try:
            return list(await asyncio.gather(*(one(order_id) for order_id in orders)))
        finally:
            await engine.dispose()

    return asyncio.run(race())


def test_a_reservation_holds_the_money(
    card_and_orders: tuple[uuid.UUID, list[uuid.UUID]], sql: Sql, db_settings: Settings
) -> None:
    card_id, [order_id, _] = card_and_orders

    assert reserve_at_once(db_settings, card_id, [order_id], 3000) == ["reserved"]

    assert balance(db_settings, card_id) == 2000
    assert sql("SELECT order_id, amount_cents FROM gift_card_ledger WHERE kind = 'reserve'") == [
        (order_id, -3000)
    ]


def test_two_orders_at_once_cant_spend_the_same_money(
    card_and_orders: tuple[uuid.UUID, list[uuid.UUID]], sql: Sql, db_settings: Settings
) -> None:
    card_id, orders = card_and_orders

    outcomes = reserve_at_once(db_settings, card_id, orders, 4000)

    # The first to get the lock holds $40 and leaves $10; the other then reads $10, not $50.
    assert sorted(outcomes) == ["refused", "reserved"]  # either may win
    assert balance(db_settings, card_id) == 1000
    assert sql("SELECT count(*) FROM gift_card_ledger WHERE kind = 'reserve'") == [(1,)]


@pytest.mark.parametrize(
    ("amount_cents", "outcome", "left"),
    [(5000, "reserved", 0), (5001, "refused", 5000)],
    ids=["all of it", "a cent too much"],
)
def test_a_card_can_be_emptied_but_not_overdrawn(
    card_and_orders: tuple[uuid.UUID, list[uuid.UUID]],
    db_settings: Settings,
    amount_cents: int,
    outcome: Outcome,
    left: int,
) -> None:
    card_id, [order_id, _] = card_and_orders
    assert reserve_at_once(db_settings, card_id, [order_id], amount_cents) == [outcome]
    assert balance(db_settings, card_id) == left
