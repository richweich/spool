"""The order state machine (`orders.settle`): every status an order can be in, times every move
`/pay` and the webhook worker can ask for. Allowed moves change the status and do what that move
means (close the cart, give back the promo use, queue the email); every other move is refused
and changes nothing. Real Postgres: the side effects are rows in other tables.
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import get_args

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_store_api_checkout import apply_promo, checkout, customer, save_address

from store_api.db import create_engine, create_sessionmaker
from store_api.models import ORDER_STATUSES, Order
from store_api.orders import ALLOWED_FROM, IllegalTransition, Outcome, settle
from store_api.settings import Settings

__all__ = ["customer"]  # a fixture, imported so pytest finds it here too
pytestmark = pytest.mark.integration

OUTCOMES: tuple[Outcome, ...] = get_args(Outcome)
# What the state machine is meant to be, written out independently of ALLOWED_FROM. Changing a
# move means changing both: a deliberate decision, not a one-line slip.
ALLOWED = {
    ("pending_payment", "requires_action"),
    ("pending_payment", "paid"),
    ("pending_payment", "declined"),
    ("requires_action", "paid"),
    ("requires_action", "declined"),
    ("pending_payment", "in_review"),
    ("requires_action", "in_review"),
    ("in_review", "paid"),  # approved (rejected is canceled, like an abandoned order)
    ("paid", "disputed"),
    # Refunds (ADR-0030). Not refunded -> disputed: that customer would be paid back twice.
    ("paid", "partially_refunded"),
    ("paid", "refunded"),
    ("partially_refunded", "refunded"),
    ("partially_refunded", "disputed"),
}


def test_allowed_from_matches_the_intended_moves() -> None:
    moves = {(start, to) for to, starts in ALLOWED_FROM.items() for start in starts}
    assert moves == ALLOWED
    assert {start for start, _ in moves} <= set(ORDER_STATUSES)  # no typos in status names


def order_in(client: TestClient, sql: Sql, status: str) -> uuid.UUID:
    """An order with a reserved promo use, moved to `status` by hand."""
    apply_promo(client)
    order_id = uuid.UUID(checkout(client, save_address(client)).json()["id"])
    sql("UPDATE orders SET status = :status WHERE id = :id", {"status": status, "id": order_id})
    return order_id


def run_settle(settings: Settings, order_id: uuid.UUID, to: Outcome) -> None:
    async def go() -> None:
        engine = create_engine(settings)
        try:
            async with create_sessionmaker(engine, settings)() as db:
                order = await db.scalar(select(Order).where(Order.id == order_id).with_for_update())
                assert order is not None
                await settle(db, order, to, datetime.now(UTC))
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(go())


def state(sql: Sql) -> tuple[str, str, int, int]:
    """Order status, cart status, promo uses, emails queued."""
    [(order, cart, used, emails)] = sql(
        "SELECT o.status, c.status, p.used, (SELECT count(*) FROM emails)"
        " FROM orders o JOIN carts c ON c.id = o.cart_id, promo_codes p"
    )
    return order, cart, used, emails


@pytest.mark.parametrize("to", OUTCOMES)
@pytest.mark.parametrize("start", ORDER_STATUSES)
def test_every_move(
    start: str, to: Outcome, customer: TestClient, sql: Sql, db_settings: Settings
) -> None:
    order_id = order_in(customer, sql, start)
    before = state(sql)
    assert before == (start, "open", 1, 0)

    if (start, to) not in ALLOWED:
        with pytest.raises(IllegalTransition) as refused:
            run_settle(db_settings, order_id, to)
        assert refused.value.current == start
        assert state(sql) == before  # refused means nothing happened
        return

    run_settle(db_settings, order_id, to)
    expected = {
        # The basket was bought: the cart closes, the reserved promo use is spent, and the
        # confirmation email is queued in the same transaction (ADR-0011, ADR-0013).
        "paid": ("paid", "checked_out", 1, 1),
        # The attempt failed: the cart stays open for another try, the promo use comes back.
        "declined": ("declined", "open", 0, 0),
        # Held for review: the basket is bought (the cart closes, the promo use stays used), but
        # nothing is confirmed, so no email yet. Shipments and gift cards:
        # test_store_api_review_hold.py.
        "in_review": ("in_review", "checked_out", 1, 0),
        # 3D Secure: nothing is decided yet.
        "requires_action": ("requires_action", "open", 1, 0),
        # The bank takes the money back. The promo use stays used (`order_in` didn't close the
        # cart). Gift cards and shipments: test_store_api_disputes.py.
        "disputed": ("disputed", "open", 1, 0),
        # Money given back: a full refund undoes the sale like a dispute (gift cards and
        # shipments: test_store_api_refunds.py), a partial one changes nothing else.
        "refunded": ("refunded", "open", 1, 0),
        "partially_refunded": ("partially_refunded", "open", 1, 0),
    }
    assert state(sql) == expected[to]
