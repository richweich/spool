"""Orders nobody came back to pay: a closed tab during 3D Secure, a payment whose answer was lost
(S4). Nothing tells us that a customer left, so every order has a deadline, `pay_by`, set at
checkout. After it the worker ends the order, which gives back what it was holding: gift card
money, a promo use, its shipments. The cart stays open, so the customer can still check out again.

It ends the way checkout replaces an unpaid order (`orders.end_unpaid_order`): the payment is
canceled on the provider's side first. If it had gone through after all, and we never heard, the
order is paid instead. So this also catches payments whose webhook never arrived.

One order per transaction, `FOR UPDATE SKIP LOCKED` like the worker's other queues, but on the
**cart**: it comes first in the lock order (orders.py), and a customer who is checking out or
paying right now holds it, so their order is skipped, not waited for.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from store_api.clock import Clock
from store_api.models import ORDER_UNPAID_STATUSES, Cart, Order
from store_api.orders import end_unpaid_order
from store_api.payments import CancelOutcome, PaymentProvider, PaymentProviderUnavailable

log = structlog.get_logger(__name__)

# When an order can't be ended (the provider is down), the others go first. No limit on tries: the
# order holds a customer's money, so giving up is never right.
RETRY_AFTER = timedelta(minutes=5)


@dataclass(frozen=True)
class Ended:
    order_id: uuid.UUID
    outcome: CancelOutcome | Literal["retry"]


async def end_next_abandoned_order(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, provider: PaymentProvider
) -> Ended | None:
    """End the order that is longest past its deadline, if any, and say how that went."""
    now = clock.now()
    overdue = (Order.status.in_(ORDER_UNPAID_STATUSES), Order.pay_by <= now)
    async with sessionmaker() as db:
        cart_id = await db.scalar(
            select(Cart.id)
            .join(Order, Order.cart_id == Cart.id)
            .where(*overdue)
            .order_by(Order.pay_by)
            .limit(1)
            .with_for_update(of=Cart, skip_locked=True)
        )
        if cart_id is None:
            return None
        # Read again now that the cart is locked: it may have been paid or replaced just before.
        order = await db.scalar(
            select(Order).where(Order.cart_id == cart_id, *overdue).with_for_update()
        )
        if order is None:
            return None
        order_id = order.id
        outcome: CancelOutcome | Literal["retry"]
        try:
            async with db.begin_nested():  # a failure undoes its changes and keeps the locks
                outcome = await end_unpaid_order(db, provider, order, now)
        except Exception as error:
            if isinstance(error, PaymentProviderUnavailable):
                log.warning("abandoned_order_provider_unavailable", order_id=str(order_id))
            else:
                log.exception("abandoned_order_failed", order_id=str(order_id))
            outcome = "retry"
            await db.execute(
                update(Order)
                .where(Order.id == order_id)
                .values(pay_by=now + RETRY_AFTER)
                .execution_options(synchronize_session=False)
            )
        await db.commit()
    return Ended(order_id, outcome)
