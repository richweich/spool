"""Cart rules shared by the cart API and auth: the guest cookie, the line cap, and merging a
visitor's cart into their account when they log in or sign up.

Merging runs inside the login's own transaction (auth.py commits it with the new session), so a
login either takes the guest cart with it or doesn't happen.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import Uuid, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.hashing import sha256_hex
from store_api.models import Cart, CartItem, Order, PromoCode
from store_api.tokens import is_token

CART_COOKIE = "spool_cart"
# Per line. Plenty for gifts, and a bound fraud rules can lean on later: bulk quantities of
# resellable items are a classic stolen-card pattern.
MAX_LINE_QUANTITY = 10


def normalize_promo_code(code: str) -> str:
    return code.strip().upper()


def discount_cents(subtotal_cents: int, percent_off: int) -> int:
    """Rounded down to the cent: the customer never gets more off than the code says."""
    return subtotal_cents * percent_off // 100


async def live_promo(db: AsyncSession, code: str, now: datetime) -> PromoCode | None:
    """The promo code if it can be used at `now` (inside its dates, uses left), else None."""
    promo: PromoCode | None = await db.scalar(
        select(PromoCode).where(
            PromoCode.code == normalize_promo_code(code),
            or_(PromoCode.valid_from.is_(None), PromoCode.valid_from <= now),
            or_(PromoCode.valid_to.is_(None), PromoCode.valid_to > now),
            or_(PromoCode.max_uses.is_(None), PromoCode.used < PromoCode.max_uses),
        )
    )
    return promo


async def reserve_promo_use(db: AsyncSession, code: str, now: datetime) -> int | None:
    """Count one use of the code if it is still live; its percent off, or None. One statement, so
    two checkouts racing for a code's last use can't both get it."""
    percent_off: int | None = await db.scalar(
        update(PromoCode)
        .where(
            PromoCode.code == normalize_promo_code(code),
            or_(PromoCode.valid_from.is_(None), PromoCode.valid_from <= now),
            or_(PromoCode.valid_to.is_(None), PromoCode.valid_to > now),
            or_(PromoCode.max_uses.is_(None), PromoCode.used < PromoCode.max_uses),
        )
        .values(used=PromoCode.used + 1)
        .returning(PromoCode.percent_off)
    )
    return percent_off


async def release_promo_use(db: AsyncSession, code: str | None) -> None:
    """Give back the use an order reserved, when that order is canceled or declined."""
    if code:
        await db.execute(
            update(PromoCode).where(PromoCode.code == code).values(used=PromoCode.used - 1)
        )


@dataclass(frozen=True)
class GuestCartMoved:
    """The guest cart's lines are now in the account: `into_cart_id` is the guest cart itself
    when it was adopted."""

    from_cart_id: uuid.UUID
    into_cart_id: uuid.UUID
    item_count: int  # lines that came from the guest cart


KEPT: Final = "kept"


async def merge_guest_cart(
    db: AsyncSession, cart_token: str | None, user_id: uuid.UUID, now: datetime
) -> GuestCartMoved | Literal["kept"] | None:
    """Move the visitor's open cart into the user's account. Doesn't commit. Returns what moved,
    None when there was no guest cart, and KEPT when it was kept for later (below), so its cookie
    must stay.

    - No open account cart: the guest cart is adopted (its owner becomes the user), keeping its
      created_at, since cart age is a fraud feature.
    - Otherwise its lines are added to the account cart (same product and personalization:
      quantities summed, capped at MAX_LINE_QUANTITY) and it is closed as `merged`, kept as
      history ("this order's cart started as a guest cart"). Its promo code comes along unless
      the account cart already has one.

    - Unless the account cart has a live order (one being paid for, or in review): its lines
      must keep matching that order (ADR-0018), and a login can't wait for the payment provider
      to cancel it. The guest cart stays open under its cookie and merges at a later login.

    Two logins racing from one browser: the guest cart row is locked, so the second waits, then
    finds it no longer open and does nothing.
    """
    if not is_token(cart_token):
        return None
    guest_id: uuid.UUID | None = await db.scalar(
        select(Cart.id)
        .where(Cart.guest_token_hash == sha256_hex(cart_token), Cart.status == "open")
        .with_for_update()
    )
    if guest_id is None:
        return None
    item_count = await db.scalar(select(func.count()).where(CartItem.cart_id == guest_id)) or 0

    account_id = await _open_account_cart(db, user_id)
    if account_id is None:
        try:
            # A savepoint: if the user's other device opens a cart between the check above and
            # this update, the one-open-cart index refuses it and only this step rolls back.
            async with db.begin_nested():
                await db.execute(
                    update(Cart)
                    .where(Cart.id == guest_id)
                    .values(user_id=user_id, guest_token_hash=None, updated_at=now)
                )
            return GuestCartMoved(guest_id, guest_id, item_count)
        except IntegrityError as refused:
            account_id = await _open_account_cart(db, user_id)
            if account_id is None:  # impossible: an open account cart is why it was refused
                raise RuntimeError("guest cart adoption refused, no account cart") from refused

    live_order = await db.scalar(
        select(Order.id).where(
            Order.cart_id == account_id, Order.status.not_in(("declined", "canceled"))
        )
    )
    if live_order is not None:
        return KEPT

    # Copy every guest line into the account cart in one statement; a line the account cart
    # already has collides on the one-line-per-variant constraint and adds up instead.
    moved = insert(CartItem).from_select(
        ["cart_id", "product_id", "quantity", "personalization", "added_at"],
        select(
            literal(account_id, Uuid()),
            CartItem.product_id,
            CartItem.quantity,
            CartItem.personalization,
            CartItem.added_at,
        ).where(CartItem.cart_id == guest_id),
    )
    await db.execute(
        moved.on_conflict_do_update(
            constraint="cart_items_one_line_per_variant",
            set_={
                "quantity": func.least(
                    CartItem.quantity + moved.excluded.quantity, MAX_LINE_QUANTITY
                )
            },
        )
    )
    await db.execute(
        update(Cart).where(Cart.id == guest_id).values(status="merged", updated_at=now)
    )
    guest_promo = select(Cart.promo_code).where(Cart.id == guest_id).scalar_subquery()
    await db.execute(
        update(Cart)
        .where(Cart.id == account_id)
        .values(updated_at=now, promo_code=func.coalesce(Cart.promo_code, guest_promo))
    )
    return GuestCartMoved(guest_id, account_id, item_count)


async def _open_account_cart(db: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    cart_id: uuid.UUID | None = await db.scalar(
        select(Cart.id).where(Cart.user_id == user_id, Cart.status == "open").with_for_update()
    )
    return cart_id
