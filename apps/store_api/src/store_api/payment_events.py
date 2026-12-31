"""What a Stripe event does to our records. Run by the worker, inside one transaction per event.

Only two events matter in S2:
- `payment_intent.succeeded`: the money moved. Usually /pay already knew (no 3D Secure), so the
  order is already paid and nothing changes. After 3D Secure, this is how the order gets paid.
- `payment_intent.payment_failed`: e.g. the customer failed or abandoned 3D Secure. The order
  is declined and its promo use given back.

Everything is decided from our own state, not from event order: Stripe doesn't promise order,
and the same event can come twice. `orders.settle` refuses moves that make no sense (paid ->
declined), so a late or repeated event is a no-op.
"""

from datetime import datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.models import Order, Payment, WebhookEvent
from store_api.orders import IllegalTransition, lock_cart_and_order, settle

Applied = Literal["applied", "already_applied", "conflict", "ignored"]


class PaymentNotFound(Exception):
    """No payment with this provider ID yet. The /pay request that creates it may still be in
    its transaction (Stripe can answer and send the event before we commit), so: try later."""


async def _payment_and_order(
    db: AsyncSession, provider: str, payment_id: str
) -> tuple[Payment, Order]:
    payment = await db.scalar(
        select(Payment).where(
            Payment.provider == provider, Payment.provider_payment_id == payment_id
        )
    )
    if payment is None:
        raise PaymentNotFound(payment_id)
    # The same locks, in the same order, as /pay and checkout: an event and a request for one
    # order never interleave, and never deadlock.
    order = await lock_cart_and_order(db, payment.order_id)
    if order is None:  # orders are never deleted while they have a payment
        raise RuntimeError(f"payment {payment_id} has no order")
    await db.refresh(payment)  # as it is now that its order is locked
    return payment, order


async def apply_event(db: AsyncSession, event: WebhookEvent, now: datetime) -> Applied:
    intent: dict[str, Any] = event.payload.get("data", {}).get("object", {})
    match event.type:
        case "payment_intent.succeeded":
            payment, order = await _payment_and_order(db, event.provider, str(intent["id"]))
            if order.status == "paid":
                return "already_applied"
            try:
                await settle(db, order, "paid", now)
            except IllegalTransition:
                # Money taken for an order we already declined or canceled: a person must refund
                # it (admin pages, S6). Recorded on the event, never silently dropped.
                return "conflict"
            payment.status = "succeeded"
            payment.captured_at = now
            return "applied"
        case "payment_intent.payment_failed":
            payment, order = await _payment_and_order(db, event.provider, str(intent["id"]))
            if order.status in ("declined", "canceled"):  # ended already, nothing was charged
                return "already_applied"
            try:
                await settle(db, order, "declined", now)
            except IllegalTransition:
                return "conflict"  # e.g. a failed attempt reported after a success
            error = intent.get("last_payment_error") or {}
            payment.status = "declined"
            payment.decline_code = error.get("decline_code") or error.get("code")
            return "applied"
        case _:
            return "ignored"  # Stripe sends what the endpoint subscribes to; extras are harmless
