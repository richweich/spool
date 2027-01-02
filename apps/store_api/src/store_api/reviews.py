"""Deciding an order held for review (S6): a person approves or rejects it (`admin_api.py`), or
nobody does in time and the worker rejects it at the deadline (ADR-0029).

- **Approve:** take the held money (`capture`), and the order is paid as usual: confirmation
  email, shipments released, e-gift cards scheduled, gift card money spent. If the hold is
  gone (it ran out, or was canceled at Stripe), there is nothing to take: the order is
  canceled and gives everything back. An order gift cards pay in full has no hold: it is paid.
- **Reject:** release the hold (`cancel`), and the order is canceled and gives back what it
  held, like an abandoned one (`orders.end_unpaid_order`). If the money was taken after all,
  the provider says so and the order is paid (ADR-0017); giving it back is a refund.
- A review that ends canceled, either way, emails the customer that the order couldn't be
  confirmed and nothing was charged (`emails.order_not_confirmed`), never why.
- **Deadline:** `decide_by`, `orders.REVIEW_FOR` after the order went into review: a day
  before the card hold runs out. Losing a sale beats shipping to a fraudster, and beats
  finding out afterwards that the hold is gone. `store_worker_reviews_due_soon` counts the
  reviews within `WARN_BEFORE` of it, for an alert.

Every decision writes the review row and a `review.decided` event, and the provider is asked
while the cart and order are locked (the lock order, orders.py): a webhook, a second admin or
the worker for the same order waits, then finds it decided. If the commit fails after the
provider answered, the order stays in review; deciding again asks the provider again, which
says what the payment already is.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

import structlog
from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from payguard.common import schemas as events
from store_api import outbox
from store_api.clock import Clock
from store_api.models import Cart, Email, Order, Payment, Review
from store_api.orders import end_unpaid_order, payment_ended, settle
from store_api.payments import CaptureOutcome, PaymentProvider, PaymentProviderUnavailable

log = structlog.get_logger(__name__)

Decision = Literal["approve", "reject"]
Ended = Literal["paid", "canceled"]

WARN_BEFORE = timedelta(days=1)
# The provider is down at the deadline: try again then, with other orders first. There is still
# a day of hold left, so no limit on tries.
RETRY_AFTER = timedelta(minutes=5)


class NotInReview(Exception):
    """The order isn't waiting for a review: never held, or decided already."""


async def decide(
    db: AsyncSession,
    provider: PaymentProvider,
    order: Order,
    decision: Decision,
    reviewer_id: uuid.UUID | None,
    now: datetime,
) -> Ended:
    """Carry out a decision on a locked order; `reviewer_id` None is the store at the deadline.
    Returns what the order ended as. Doesn't commit; the provider's exceptions are the caller's."""
    review = await db.scalar(
        select(Review)
        .where(Review.order_id == order.id)
        .execution_options(populate_existing=True)  # as it is now that the order is locked
    )
    if order.status != "in_review" or review is None or review.decision is not None:
        raise NotInReview(order.id)
    if decision == "approve":
        if reviewer_id is None:
            raise ValueError("only a person approves: the deadline rejects")
        ended = await _approve(db, provider, order, now)
    else:
        released = await end_unpaid_order(db, provider, order, now)
        ended = "paid" if released == "succeeded" else "canceled"
    review.decision, review.decided_by, review.decided_at = decision, reviewer_id, now
    if ended == "canceled":
        # The customer saw "we're confirming your order": tell them it won't happen, and that
        # nothing was taken. Never why: a fraudster learns nothing from it (ADR-0029).
        await db.execute(
            insert(Email)
            .values(order_id=order.id, kind="order_not_confirmed", created_at=now, send_after=now)
            .on_conflict_do_nothing(constraint="emails_one_of_each")
        )
    hashes = outbox.hashes(db)
    payload = events.ReviewDecided(
        order_id=order.id,
        user_id_hash=hashes.of(order.user_id),
        decision=decision,
        reviewer_id_hash=hashes.of(reviewer_id) if reviewer_id is not None else None,
    )
    outbox.record(
        db,
        events.ReviewDecidedEvent(event_id=outbox.new_event_id(), event_time=now, payload=payload),
    )
    return ended


async def _approve(
    db: AsyncSession, provider: PaymentProvider, order: Order, now: datetime
) -> Ended:
    payment = await db.scalar(
        select(Payment)
        .where(Payment.order_id == order.id)
        .execution_options(populate_existing=True)
    )
    if payment is None:  # gift cards pay it all: nothing is held, their money is reserved
        await settle(db, order, "paid", now)
        return "paid"
    if payment.status != "authorized":  # in review means held: anything else is a bug
        raise RuntimeError(f"order {order.id} is in review but its payment is {payment.status}")
    outcome: CaptureOutcome
    if payment.provider != provider.name:
        # Local dev switched providers (make e2e-up uses the fake): the real provider can't
        # look a fake payment up, and a fake hold holds no money.
        log.warning("payment_from_other_provider", payment_id=str(payment.id))
        outcome = "succeeded"
    else:
        outcome = await provider.capture(provider_payment_id=payment.provider_payment_id)
    await payment_ended(db, order, payment, outcome, now)
    return "paid" if outcome == "succeeded" else "canceled"


@dataclass(frozen=True)
class Overdue:
    order_id: uuid.UUID
    outcome: Ended | Literal["retry"]


def _overdue(now: datetime) -> tuple[ColumnElement[bool], ...]:
    return (Review.decision.is_(None), Review.decide_by <= now)


async def reject_next_overdue(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, provider: PaymentProvider
) -> Overdue | None:
    """Reject the review longest past its deadline, if any, and say how that went. One per
    transaction, skipping carts someone holds, like abandoned orders (abandoned.py)."""
    now = clock.now()
    async with sessionmaker() as db:
        cart_id = await db.scalar(
            select(Cart.id)
            .join(Order, Order.cart_id == Cart.id)
            .join(Review, Review.order_id == Order.id)
            .where(*_overdue(now))
            .order_by(Review.decide_by)
            .limit(1)
            .with_for_update(of=Cart, skip_locked=True)
        )
        if cart_id is None:
            return None
        # Read again now that the cart is locked: someone may have decided it just before.
        order = await db.scalar(
            select(Order)
            .join(Review, Review.order_id == Order.id)
            .where(Order.cart_id == cart_id, *_overdue(now))
            .with_for_update(of=Order)
        )
        if order is None:
            return None
        order_id = order.id
        outcome: Ended | Literal["retry"]
        try:
            async with db.begin_nested():  # a failure undoes its changes and keeps the locks
                outcome = await decide(db, provider, order, "reject", None, now)
        except Exception as error:
            if isinstance(error, PaymentProviderUnavailable):
                log.warning("overdue_review_provider_unavailable", order_id=str(order_id))
            else:
                log.exception("overdue_review_failed", order_id=str(order_id))
            outcome = "retry"
            await db.execute(
                update(Review)
                .where(Review.order_id == order_id)
                .values(decide_by=now + RETRY_AFTER)
                .execution_options(synchronize_session=False)
            )
        await db.commit()
    return Overdue(order_id, outcome)


async def count_due_soon(sessionmaker: async_sessionmaker[AsyncSession], clock: Clock) -> int:
    """Open reviews the store rejects within WARN_BEFORE, or should have already."""
    async with sessionmaker() as db:
        due = await db.scalar(
            select(func.count()).select_from(Review).where(*_overdue(clock.now() + WARN_BEFORE))
        )
    return due or 0
