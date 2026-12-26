"""How an order moves after checkout, shared by `/pay` (the answer Stripe gives right away) and
the webhook worker (the answer that comes later, e.g. after 3D Secure). One place, so both
paths close the cart, give back promo uses and queue the confirmation email the same way.

The allowed moves are written out below; anything else is refused. That refusal is what makes
a replayed or late event harmless: "paid" can't be applied to an order that is already paid,
and "declined" can't undo a payment that succeeded. (S6 adds `in_review`; refunds and disputes
come later.)
"""

from datetime import datetime
from typing import Literal

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.carts import release_promo_use
from store_api.models import Cart, Email, Order

Outcome = Literal["paid", "declined", "requires_action"]

ALLOWED_FROM: dict[Outcome, frozenset[str]] = {
    "requires_action": frozenset({"pending_payment"}),
    "paid": frozenset({"pending_payment", "requires_action"}),
    "declined": frozenset({"pending_payment", "requires_action"}),
}


class IllegalTransition(Exception):
    def __init__(self, order: Order, to: Outcome) -> None:
        super().__init__(f"order {order.id}: {order.status} -> {to} is not allowed")
        self.current = order.status


async def settle(db: AsyncSession, order: Order, to: Outcome, now: datetime) -> None:
    """Move a locked order to `to`, with what that move means for its cart and promo code."""
    if order.status not in ALLOWED_FROM[to]:
        raise IllegalTransition(order, to)
    order.status = to
    if to == "paid":
        # The basket was bought: the next visit starts a fresh cart (ADR-0011).
        await db.execute(
            update(Cart)
            .where(Cart.id == order.cart_id)
            .values(status="checked_out", updated_at=now)
        )
        # Queued in this transaction, sent by the worker (ADR-0013). DO NOTHING: an order is
        # paid once (the check above), but the unique key is the guarantee, not this code path.
        await db.execute(
            insert(Email)
            .values(order_id=order.id, kind="order_confirmation", created_at=now, send_after=now)
            .on_conflict_do_nothing(constraint="emails_order_id_kind_key")
        )
    elif to == "declined":
        await release_promo_use(db, order.promo_code)
