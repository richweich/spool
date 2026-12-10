"""Cart rules shared by the cart API and auth: the guest cookie, the line cap, and merging a
visitor's cart into their account when they log in or sign up.

Merging runs inside the login's own transaction (auth.py commits it with the new session), so a
login either takes the guest cart with it or doesn't happen.
"""

import uuid
from datetime import datetime

from sqlalchemy import Uuid, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.hashing import sha256_hex
from store_api.models import Cart, CartItem
from store_api.tokens import is_token

CART_COOKIE = "spool_cart"
# Per line. Plenty for gifts, and a bound fraud rules can lean on later: bulk quantities of
# resellable items are a classic stolen-card pattern.
MAX_LINE_QUANTITY = 10


async def merge_guest_cart(
    db: AsyncSession, cart_token: str | None, user_id: uuid.UUID, now: datetime
) -> None:
    """Move the visitor's open cart into the user's account. Doesn't commit.

    - No open account cart: the guest cart is adopted (its owner becomes the user), keeping its
      created_at, since cart age is a fraud feature.
    - Otherwise its lines are added to the account cart (same product and personalization:
      quantities summed, capped at MAX_LINE_QUANTITY) and it is closed as `merged`, kept as
      history ("this order's cart started as a guest cart").

    Two logins racing from one browser: the guest cart row is locked, so the second waits, then
    finds it no longer open and does nothing.
    """
    if not is_token(cart_token):
        return
    guest_id: uuid.UUID | None = await db.scalar(
        select(Cart.id)
        .where(Cart.guest_token_hash == sha256_hex(cart_token), Cart.status == "open")
        .with_for_update()
    )
    if guest_id is None:
        return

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
            return
        except IntegrityError as refused:
            account_id = await _open_account_cart(db, user_id)
            if account_id is None:  # impossible: an open account cart is why it was refused
                raise RuntimeError("guest cart adoption refused, no account cart") from refused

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
    await db.execute(update(Cart).where(Cart.id == account_id).values(updated_at=now))


async def _open_account_cart(db: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    cart_id: uuid.UUID | None = await db.scalar(
        select(Cart.id).where(Cart.user_id == user_id, Cart.status == "open").with_for_update()
    )
    return cart_id
