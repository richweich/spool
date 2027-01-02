"""What a Stripe event does to our records. Run by the worker, inside one transaction per event.

These events matter:
- `payment_intent.succeeded`: the money moved. Usually /pay already knew (no 3D Secure), so the
  order is already paid and nothing changes. After 3D Secure, this is how the order gets paid.
- `payment_intent.amount_capturable_updated`: the money is held (manual capture, for review).
  Usually /pay already knew. After 3D Secure, this is how the order goes into review.
- `payment_intent.payment_failed`: e.g. the customer failed or abandoned 3D Secure. The order
  is declined and its promo use given back.
- `charge.dispute.*`: the buyer's bank takes the money back, often because the card was stolen.
  The order is disputed, and what is left on the gift cards it bought is voided. The dispute's
  status decides, not the event's name: `created` is also sent for an inquiry (`warning_...`),
  where the bank only asks and no money moves. If that becomes a real dispute, a later event
  says so. A dispute we win doesn't undo anything: a person decides that.
- `refund.created`: someone gave money back, in Stripe's Dashboard for now (ADR-0030). Each
  refund is stored once, by its ID. When they add up to what was taken, the order is refunded
  and undone like a lost dispute; until then it is `partially_refunded` and nothing else
  changes. Stripe's own advice is this event, not `charge.refunded`: that one carries the
  charge's running total, not the refund, so two partial refunds that arrive out of order, or
  twice, can't be told apart.

Everything is decided from our own state, not from event order: Stripe doesn't promise order,
and the same event can come twice. `orders.settle` refuses moves that make no sense (paid ->
declined), so a late or repeated event is a no-op.
"""

from datetime import datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common import schemas as events
from store_api import outbox
from store_api.models import ORDER_UNPAID_STATUSES, Order, Payment, Refund, WebhookEvent
from store_api.orders import (
    IllegalTransition,
    Outcome,
    can_settle,
    lock_cart_and_order,
    settle,
)

Applied = Literal["applied", "already_applied", "conflict", "ignored"]


# The bank has taken the money, or is about to. Not here: inquiries (`warning_...`), `won`, and
# `prevented` (settled by a refund before it became a dispute).
DISPUTED = frozenset(
    {"needs_response", "under_review", "appeal_needs_response", "appeal_under_review", "lost"}
)

# Orders whose card money was taken, so it can be given back. In review it is only held (a
# refund there means it was taken some other way), and declined or canceled ones took nothing.
REFUNDABLE = frozenset({"paid", "partially_refunded", "refunded", "disputed"})


class TooEarly(Exception):
    """The event is ahead of what we know, so: try later. The /pay request that creates the
    payment may still be in its transaction (Stripe can answer and send the event before we
    commit), or an event that has to come first is still waiting."""


async def _payment_and_order(
    db: AsyncSession, provider: str, payment_id: str
) -> tuple[Payment, Order]:
    payment = await db.scalar(
        select(Payment).where(
            Payment.provider == provider, Payment.provider_payment_id == payment_id
        )
    )
    if payment is None:
        raise TooEarly(f"payment {payment_id} not found yet")
    # The same locks, in the same order, as /pay and checkout: an event and a request for one
    # order never interleave, and never deadlock.
    order = await lock_cart_and_order(db, payment.order_id)
    if order is None:  # orders are never deleted while they have a payment
        raise RuntimeError(f"payment {payment_id} has no order")
    await db.refresh(payment)  # as it is now that its order is locked
    return payment, order


def _record_dispute(
    db: AsyncSession, order: Order, payment: Payment, dispute: dict[str, Any], now: datetime
) -> None:
    """dispute.created: the amount and reason are the provider's, from the dispute itself."""
    payload = events.DisputeCreated(
        order_id=order.id,
        payment_id=payment.id,
        user_id_hash=outbox.hashes(db).of(order.user_id),
        amount_cents=int(dispute["amount"]),
        currency=str(dispute["currency"]).upper(),  # Stripe writes currencies in lowercase
        reason=str(dispute["reason"]),
    )
    event = events.DisputeCreatedEvent(
        event_id=outbox.new_event_id(), event_time=now, payload=payload
    )
    outbox.record(db, event)


async def _refund(
    db: AsyncSession, order: Order, payment: Payment, refund: dict[str, Any], now: datetime
) -> None:
    """Store the refund, move the order by what has been given back in all, and publish it."""
    amount = int(refund["amount"])  # Stripe: the refund's amount, in cents
    reason = refund.get("reason")
    db.add(
        Refund(
            payment_id=payment.id,
            provider_refund_id=str(refund["id"]),
            amount_cents=amount,
            reason=None if reason is None else str(reason),
            created_at=now,
        )
    )
    await db.flush()
    given_back = await db.scalar(
        select(func.sum(Refund.amount_cents)).where(Refund.payment_id == payment.id)
    )
    full = (given_back or 0) >= payment.amount_cents
    to: Outcome = "refunded" if full else "partially_refunded"
    # A disputed order stays disputed: the dispute undid the sale already.
    if order.status != to and can_settle(order, to):
        await settle(db, order, to, now)
    payload = events.PaymentRefunded(
        order_id=order.id,
        payment_id=payment.id,
        user_id_hash=outbox.hashes(db).of(order.user_id),
        amount_cents=amount,
        currency=payment.currency,
        full=full,
        reason=None if reason is None else str(reason),
    )
    event = events.PaymentRefundedEvent(
        event_id=outbox.new_event_id(), event_time=now, payload=payload
    )
    outbox.record(db, event)


async def apply_event(db: AsyncSession, event: WebhookEvent, now: datetime) -> Applied:
    intent: dict[str, Any] = event.payload.get("data", {}).get("object", {})
    match event.type:
        case "payment_intent.succeeded":
            payment, order = await _payment_and_order(db, event.provider, str(intent["id"]))
            if order.status in ("paid", "disputed"):  # disputed: it was paid before that
                return "already_applied"
            # In review, the money is only taken by approving (which pays the order before this
            # arrives): taken any other way, say in Stripe's Dashboard, a person looks at it.
            if order.status == "in_review" or not can_settle(order, "paid"):
                # Money taken for an order we already declined or canceled: a person must refund
                # it (admin pages, S6). Recorded on the event, never silently dropped.
                return "conflict"
            payment.status = "succeeded"  # before settle, which publishes the payment
            payment.captured_at = now
            await settle(db, order, "paid", now)
            return "applied"
        case "payment_intent.amount_capturable_updated":
            payment, order = await _payment_and_order(db, event.provider, str(intent["id"]))
            # Our payment is past the hold already: held, taken after the review, or released.
            if payment.status in ("authorized", "succeeded", "canceled"):
                return "already_applied"
            if not can_settle(order, "in_review"):
                return "conflict"  # e.g. a hold reported for an order we already declined
            payment.status = "authorized"  # before settle, which publishes the payment
            payment.authorized_at = now
            await settle(db, order, "in_review", now)
            return "applied"
        case "payment_intent.payment_failed":
            payment, order = await _payment_and_order(db, event.provider, str(intent["id"]))
            if order.status in ("declined", "canceled"):  # ended already, nothing was charged
                return "already_applied"
            if not can_settle(order, "declined"):
                return "conflict"  # e.g. a failed attempt reported after a success
            error = intent.get("last_payment_error") or {}
            payment.status = "declined"  # before settle, which publishes the payment
            payment.decline_code = error.get("decline_code") or error.get("code")
            await settle(db, order, "declined", now)
            return "applied"
        case "charge.dispute.created" | "charge.dispute.updated" | "charge.dispute.funds_withdrawn":
            dispute = event.payload["data"]["object"]
            if dispute["status"] not in DISPUTED or dispute["payment_intent"] is None:
                return "ignored"
            payment, order = await _payment_and_order(
                db, event.provider, str(dispute["payment_intent"])
            )
            if order.status == "disputed":
                return "already_applied"
            if order.status in ORDER_UNPAID_STATUSES:
                raise TooEarly(f"order {order.id} isn't paid yet")
            try:
                await settle(db, order, "disputed", now)
            except IllegalTransition:
                return "conflict"
            _record_dispute(db, order, payment, dispute, now)
            return "applied"
        case "refund.created":
            refund = event.payload["data"]["object"]
            if refund.get("payment_intent") is None:
                return "ignored"  # not a refund of a payment (Stripe refunds other things too)
            payment, order = await _payment_and_order(
                db, event.provider, str(refund["payment_intent"])
            )
            stored = select(Refund.id).where(Refund.provider_refund_id == str(refund["id"]))
            if await db.scalar(stored) is not None:
                return "already_applied"
            if order.status in ORDER_UNPAID_STATUSES:
                raise TooEarly(f"order {order.id} isn't paid yet")
            if order.status not in REFUNDABLE:
                return "conflict"  # money we never took, as far as we know: a person looks
            await _refund(db, order, payment, refund, now)
            return "applied"
        case _:
            return "ignored"  # Stripe sends what the endpoint subscribes to; extras are harmless
