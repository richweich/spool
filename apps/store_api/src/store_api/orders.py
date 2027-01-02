"""How an order moves after checkout, shared by `/pay` (the answer Stripe gives right away), the
webhook worker (the answer that comes later, e.g. after 3D Secure), checkout (which cancels
the attempt it replaces), and the worker again for orders nobody came back to pay
(`abandoned.py`). One place, so every path closes the cart, gives back promo uses and
queues the confirmation email the same way, releases or cancels the shipments, and spends or
gives back the gift card money the order held.

The allowed moves are written out below; anything else is refused. That refusal is what makes
a replayed or late event harmless: "paid" can't be applied to an order that is already paid,
and "declined" can't undo a payment that succeeded.

**Refunds** (S6, ADR-0030): a full refund undoes the sale like a lost dispute does. A partial
one is only recorded (`partially_refunded`): the provider doesn't say which item it was for, and
it is usually goodwill (late flowers, a chipped lamp), so the gift cards and boxes stay.

**In review** (S6): PayGuard (or the fallback) said `review`. The card's money is held, not
taken (manual capture), the gift card money the order uses stays reserved, the cart is closed,
shipments wait `on_hold`, and the e-gift cards it buys wait unissued. Nothing is emailed yet: a
review (`reviews.py`) decides between paid (and its confirmation email) and canceled, and the
store rejects it itself if nobody decides within `REVIEW_FOR` (ADR-0029).

**Locks:** every path that changes an order locks its cart first, then the order
(`lock_cart_and_order`). Checkout starts from the cart and `settle("paid")` writes to it, so with
two lock orders a checkout and a payment for the same cart could each hold one row and wait
forever for the other. A gift card that pays for the order comes last (`gift_card_ledger.reserve`).
"""

import contextlib
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any, Literal

import structlog
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common import schemas as events
from store_api import fulfillment, gift_card_ledger, gift_cards, outbox
from store_api.carts import release_promo_use
from store_api.errors import ApiError
from store_api.models import ORDER_UNPAID_STATUSES, Cart, Email, Order, Payment, Review
from store_api.payments import (
    CancelOutcome,
    InvalidPaymentToken,
    PaymentProvider,
    PaymentProviderUnavailable,
)

log = structlog.get_logger(__name__)

# How long an order waits for a person's review before the store rejects it (ADR-0029): a day
# before the card hold runs out (7 days for an online card payment), so the store releases it
# rather than finding out afterwards.
REVIEW_FOR = timedelta(days=6)

Outcome = Literal[
    "paid",
    "declined",
    "requires_action",
    "in_review",
    "partially_refunded",
    "refunded",
    "disputed",
]

ALLOWED_FROM: dict[Outcome, frozenset[str]] = {
    "requires_action": frozenset({"pending_payment"}),
    "in_review": frozenset({"pending_payment", "requires_action"}),
    "paid": frozenset({"pending_payment", "requires_action", "in_review"}),  # in review: approved
    "declined": frozenset({"pending_payment", "requires_action"}),
    "partially_refunded": frozenset({"paid"}),
    "refunded": frozenset({"paid", "partially_refunded"}),
    # Not from refunded: the money is back already. A bank taking it a second time is for a
    # person (the webhook is a conflict).
    "disputed": frozenset({"paid", "partially_refunded"}),
}


class IllegalTransition(Exception):
    def __init__(self, order: Order, to: Outcome) -> None:
        super().__init__(f"order {order.id}: {order.status} -> {to} is not allowed")
        self.current = order.status


def can_settle(order: Order, to: Outcome) -> bool:
    """Whether settle would accept the move: check first, when other rows change before it."""
    return order.status in ALLOWED_FROM[to]


async def settle(db: AsyncSession, order: Order, to: Outcome, now: datetime) -> None:
    """Move a locked order to `to`, with what that move means for its cart and promo code. A
    payment that succeeded or was declined is published from here, so update the payment row
    first: every path that pays or declines an order goes through this one function."""
    if not can_settle(order, to):
        raise IllegalTransition(order, to)
    was, order.status = order.status, to
    if to in ("paid", "declined", "in_review"):
        await _record_payment(db, order, to, now, approved=was == "in_review")
    if to in ("paid", "in_review"):
        # The basket was bought (or is held for review): the next visit starts a fresh cart
        # (ADR-0011).
        await db.execute(
            update(Cart)
            .where(Cart.id == order.cart_id)
            .values(status="checked_out", updated_at=now)
        )
    if to == "in_review":
        # The money is held, nothing is taken: gift card money stays reserved, its e-gift cards
        # stay pending, and its shipments wait for the review.
        db.add(Review(order_id=order.id, opened_at=now, decide_by=now + REVIEW_FOR))
        await fulfillment.hold(db, order)
    elif to == "paid":
        # Queued in this transaction, sent by the worker (ADR-0013). DO NOTHING: an order is
        # paid once (the check above), but the unique key is the guarantee, not this code path.
        await db.execute(
            insert(Email)
            .values(order_id=order.id, kind="order_confirmation", created_at=now, send_after=now)
            .on_conflict_do_nothing(constraint="emails_one_of_each")
        )
        await fulfillment.release(db, order, now)
        await gift_cards.schedule(db, order.id, now)
        await gift_card_ledger.spend(db, order, now)
    elif to == "declined":
        await _give_back(db, order, now)
    elif to in ("disputed", "refunded"):
        # The money is being taken back, or was given back: stop what hasn't left yet. A box on
        # its way is gone, and so is gift card money already spent.
        await fulfillment.cancel(db, order, now)
        await gift_cards.void_bought(db, order.id, now, "dispute" if to == "disputed" else "refund")


async def _record_payment(
    db: AsyncSession,
    order: Order,
    to: Literal["paid", "declined", "in_review"],
    now: datetime,
    *,
    approved: bool,
) -> None:
    """Publish what the card payment did. An order gift cards pay in full has none. `approved`:
    paid after a review, so the hold was published already and only the capture is news."""
    payment = await db.scalar(select(Payment).where(Payment.order_id == order.id))
    if payment is None:
        return
    # The fields every payment event has, typed once.
    money = events.PaymentCaptured(
        order_id=order.id,
        payment_id=payment.id,
        user_id_hash=outbox.hashes(db).of(order.user_id),
        amount_cents=payment.amount_cents,
        currency=payment.currency,
    )
    card = events.Card(
        brand=payment.card_brand,
        country=payment.card_country,
        funding=payment.card_funding,
        fingerprint_hash=payment.card_fingerprint_hash,
    )
    if to == "in_review":
        # Manual capture: authorized now; captured when the review approves (or never).
        held = events.PaymentAuthorized(**money.model_dump(), capture="manual", card=card)
        outbox.record(db, events.PaymentAuthorizedEvent(**_envelope(now), payload=held))
    elif to == "paid" and approved:
        outbox.record(db, events.PaymentCapturedEvent(**_envelope(now), payload=money))
    elif to == "paid":
        # Automatic capture: authorized and captured at once.
        authorized = events.PaymentAuthorized(**money.model_dump(), capture="automatic", card=card)
        outbox.record(db, events.PaymentAuthorizedEvent(**_envelope(now), payload=authorized))
        outbox.record(db, events.PaymentCapturedEvent(**_envelope(now), payload=money))
    else:
        declined = events.PaymentDeclined(
            **money.model_dump(), card=card, decline_code=payment.decline_code
        )
        outbox.record(db, events.PaymentDeclinedEvent(**_envelope(now), payload=declined))


def _record_payment_canceled(
    db: AsyncSession, order: Order, payment: Payment, now: datetime
) -> None:
    payload = events.PaymentCanceled(
        order_id=order.id,
        payment_id=payment.id,
        user_id_hash=outbox.hashes(db).of(order.user_id),
        amount_cents=payment.amount_cents,
        currency=payment.currency,
    )
    outbox.record(db, events.PaymentCanceledEvent(**_envelope(now), payload=payload))


def _envelope(now: datetime) -> dict[str, Any]:
    return {"event_id": outbox.new_event_id(), "event_time": now}


async def _give_back(db: AsyncSession, order: Order, now: datetime) -> None:
    """What an order that won't happen was holding: its promo use, its shipments, the gift cards
    it was buying, and the gift card money it was going to pay with."""
    await release_promo_use(db, order.promo_code)
    await fulfillment.cancel(db, order, now)
    await gift_cards.cancel(db, order.id)
    await gift_card_ledger.release(db, order.id, now)


async def lock_cart_and_order(
    db: AsyncSession, order_id: uuid.UUID, user_id: uuid.UUID | None = None
) -> Order | None:
    """Lock the order's cart, then the order (the one lock order, see above), and return the
    order as it is now. With `user_id`, someone else's order is None, like a missing one."""
    found = select(Order.cart_id).where(Order.id == order_id)
    if user_id is not None:
        found = found.where(Order.user_id == user_id)
    cart_id = await db.scalar(found)
    if cart_id is None:
        return None
    await db.execute(select(Cart.id).where(Cart.id == cart_id).with_for_update())
    order: Order | None = await db.scalar(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        # The session may hold this order from before the lock (/pay commits between its two
        # steps): read its row again rather than trust the copy.
        .execution_options(populate_existing=True)
    )
    return order


async def cancel_unpaid_order(
    db: AsyncSession, provider: PaymentProvider, cart_id: uuid.UUID, now: datetime
) -> None:
    """Free a locked cart for a new checkout: cancel its order that isn't paid yet and give back
    its promo use (ADR-0011). An order further along (in review, paid) can't be replaced: 409.

    If that order has a payment on the provider's side, it may have been charged (a confirm
    whose answer was lost) or be waiting for 3D Secure. It is canceled there first (ADR-0017):
    once canceled it can never be charged, and if it already was, the provider says so, the
    order is paid instead, and the customer is told rather than charged again. That talk to the
    provider is committed at once, so it can't be rolled back by whatever the caller does next;
    the cart lock is taken again afterwards.
    """
    while True:
        order = await db.scalar(
            select(Order)
            .where(Order.cart_id == cart_id, Order.status.not_in(("declined", "canceled")))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if order is None:
            return
        if order.status not in ORDER_UNPAID_STATUSES:
            raise ApiError(
                409, "order_in_progress", "This cart is already being paid for. Check your orders."
            )
        payment = await _open_payment(db, order)
        if payment is None:
            await _cancel(db, order, now)
            return  # nothing on the provider's side: the caller's transaction decides

        with provider_errors():
            outcome = await _cancel_with_payment(db, provider, order, payment, now)
        await db.commit()
        if outcome == "succeeded":
            raise ApiError(
                409,
                "order_paid",
                "Your earlier payment went through, so we didn't charge you again."
                " Your confirmation email is on its way.",
            )
        # The commit ended the cart lock. Take it again and look once more: another checkout
        # may have created an order in between.
        await db.execute(select(Cart.id).where(Cart.id == cart_id).with_for_update())


async def end_unpaid_order(
    db: AsyncSession, provider: PaymentProvider, order: Order, now: datetime
) -> CancelOutcome:
    """End a locked order that isn't paid yet (unpaid, or in review with its money held):
    canceled, or paid if its payment turns out to have gone through. Doesn't commit. The
    provider's exceptions are the caller's to handle."""
    payment = await _open_payment(db, order)
    if payment is None:
        await _cancel(db, order, now)
        return "canceled"
    return await _cancel_with_payment(db, provider, order, payment, now)


async def _open_payment(db: AsyncSession, order: Order) -> Payment | None:
    """The order's payment, if it exists on the provider's side and may still be charged (or
    is held: canceling releases the hold)."""
    payment: Payment | None = await db.scalar(
        select(Payment)
        .where(
            Payment.order_id == order.id,
            Payment.status.in_(("pending", "requires_action", "authorized")),
        )
        .execution_options(populate_existing=True)
    )
    return payment


async def _cancel_with_payment(
    db: AsyncSession, provider: PaymentProvider, order: Order, payment: Payment, now: datetime
) -> CancelOutcome:
    """Cancel the payment on the provider's side, then the order. The provider decides which it
    was (ADR-0017): one that already went through can't be canceled, so its order is paid."""
    outcome: CancelOutcome
    if payment.provider != provider.name:
        # Local dev switched providers (make e2e-up uses the fake): a fake payment never
        # moved money, and the real provider can't look it up.
        log.warning("payment_from_other_provider", payment_id=str(payment.id))
        outcome = "canceled"
    else:
        outcome = await provider.cancel(provider_payment_id=payment.provider_payment_id)
    await payment_ended(db, order, payment, outcome, now)
    return outcome


async def payment_ended(
    db: AsyncSession,
    order: Order,
    payment: Payment,
    outcome: Literal["succeeded", "canceled"],
    now: datetime,
) -> None:
    """The provider says how a locked order's payment ended: taken, so the order is paid; or
    canceled for good (or its hold released), so the order is canceled and gives back what it
    held."""
    payment.status = outcome
    if outcome == "succeeded":
        payment.captured_at = now
        await settle(db, order, "paid", now)
    else:
        _record_payment_canceled(db, order, payment, now)
        await _cancel(db, order, now)


async def _cancel(db: AsyncSession, order: Order, now: datetime) -> None:
    order.status = "canceled"
    await _give_back(db, order, now)


@contextlib.contextmanager
def provider_errors() -> Iterator[None]:
    """The provider's two exceptions, as the customer's answers."""
    try:
        yield
    except InvalidPaymentToken:
        raise ApiError(
            400, "invalid_payment_token", "Your card details expired. Enter them again."
        ) from None
    except PaymentProviderUnavailable:
        raise ApiError(
            503,
            "payment_unavailable",
            "We couldn't reach our payment provider. Try again in a moment.",
        ) from None
