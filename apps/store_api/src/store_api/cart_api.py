"""The shopping cart: read it, add, update and remove lines. Works for visitors and logged-in users.

A logged-in user's cart is keyed by user_id. A visitor's cart is keyed by the SHA-256 of a random
`spool_cart` cookie, set when their first item is added; GET never creates a cart, so crawlers
leave no rows behind. Merging a visitor's cart into their account at login is S2's guest-cart
merge task; until then a logged-in user simply sees their own cart.

Concurrency rests on the database (see Cart and CartItem in models.py): the partial unique index
allows one open cart per owner, so two first adds racing each other end up in the same cart, and
an identical line bumps its quantity in one atomic upsert instead of a read-then-write.

CSRF: a visitor's cart cookie is ambient too, but SameSite=Lax keeps browsers from sending it on
cross-site POSTs, and the Fetch-Metadata check (csrf.py) refuses those anyway. The synchronizer
token applies once there is a session, as on every other unsafe endpoint.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, delete, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.auth import OptionalUser
from store_api.catalog_api import ProductSummary
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.errors import ApiError, ErrorResponse
from store_api.hashing import sha256_hex
from store_api.models import Cart, CartItem, Product, User
from store_api.settings import Settings
from store_api.tokens import is_token, new_token

CART_COOKIE = "spool_cart"
# Long enough that a visitor coming back next week still finds their cart; refreshed on each add.
_CART_COOKIE_MAX_AGE = timedelta(days=30)
# Per line. Plenty for gifts, and a bound fraud rules can lean on later: bulk quantities of
# resellable items are a classic stolen-card pattern.
MAX_LINE_QUANTITY = 10

router = APIRouter(prefix="/api/cart", tags=["cart"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]
CartToken = Annotated[str | None, Cookie(alias=CART_COOKIE)]


class AddItemRequest(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=MAX_LINE_QUANTITY)
    # Personalization (engraving text, voice messages) arrives in S3; until then lines are plain.


class UpdateItemRequest(BaseModel):
    quantity: int = Field(ge=0, le=MAX_LINE_QUANTITY)  # 0 removes the line


class CartLine(BaseModel):
    id: uuid.UUID
    product: ProductSummary
    quantity: int
    line_total_cents: int
    # False when the product was deactivated after it was added. The line stays visible (the
    # customer should see what happened) but counts toward neither the subtotal nor the badge.
    available: bool


class CartOut(BaseModel):
    lines: list[CartLine]
    item_count: int  # the header badge: total quantity of available lines
    subtotal_cents: int  # at current prices; shipping and discounts come with /cart/quote


_EMPTY = CartOut(lines=[], item_count=0, subtotal_cents=0)


@dataclass(frozen=True)
class _Owner:
    """Who a cart belongs to: exactly one of the two, like the carts_one_owner CHECK."""

    user_id: uuid.UUID | None = None
    guest_token_hash: str | None = None

    def owns(self) -> ColumnElement[bool]:
        if self.user_id is not None:
            return Cart.user_id == self.user_id
        return Cart.guest_token_hash == self.guest_token_hash


def _owner(user: User | None, cart_token: str | None) -> _Owner | None:
    """The cart owner for this request, or None for a visitor who has no cart yet."""
    if user is not None:
        return _Owner(user_id=user.id)
    if is_token(cart_token):
        return _Owner(guest_token_hash=sha256_hex(cart_token))
    return None


def _set_cart_cookie(request: Request, response: Response, token: str) -> None:
    settings: Settings = request.app.state.settings
    response.set_cookie(
        CART_COOKIE,
        token,
        max_age=int(_CART_COOKIE_MAX_AGE.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


async def _find_open_cart(db: AsyncSession, owner: _Owner) -> uuid.UUID | None:
    cart_id: uuid.UUID | None = await db.scalar(
        select(Cart.id).where(owner.owns(), Cart.status == "open")
    )
    return cart_id


async def _open_cart(db: AsyncSession, owner: _Owner, now: datetime) -> uuid.UUID:
    """The owner's open cart, created if there is none. Safe under concurrent first adds: the
    loser's insert hits the partial unique index and does nothing, then both read the winner's."""
    owner_column = Cart.user_id if owner.user_id is not None else Cart.guest_token_hash
    await db.execute(
        insert(Cart)
        .values(
            user_id=owner.user_id,
            guest_token_hash=owner.guest_token_hash,
            created_at=now,
            updated_at=now,
        )
        # Literal SQL, not a bound parameter: Postgres matches ON CONFLICT to a partial index
        # only when it can see that this predicate implies the index's own WHERE clause.
        .on_conflict_do_nothing(index_elements=[owner_column], index_where=text("status = 'open'"))
    )
    cart_id = await _find_open_cart(db, owner)
    if cart_id is None:  # only if the cart was checked out between the two statements
        raise ApiError(409, "cart_changed", "Your cart just changed. Please try again.")
    return cart_id


async def _cart_view(db: AsyncSession, cart_id: uuid.UUID | None) -> CartOut:
    if cart_id is None:
        return _EMPTY
    rows = (
        await db.execute(
            select(CartItem, Product)
            .join(Product, Product.id == CartItem.product_id)
            .where(CartItem.cart_id == cart_id)
            .order_by(CartItem.added_at, CartItem.id)
        )
    ).all()
    lines = [
        CartLine(
            id=item.id,
            product=ProductSummary.model_validate(product, from_attributes=True),
            quantity=item.quantity,
            line_total_cents=item.quantity * product.price_cents,
            available=product.active,
        )
        for item, product in rows
    ]
    available = [line for line in lines if line.available]
    return CartOut(
        lines=lines,
        item_count=sum(line.quantity for line in available),
        subtotal_cents=sum(line.line_total_cents for line in available),
    )


@router.get("")
async def get_cart(db: Db, user: OptionalUser, cart_token: CartToken = None) -> CartOut:
    """The current cart; empty (and never created) for a visitor who hasn't added anything."""
    owner = _owner(user, cart_token)
    return await _cart_view(db, await _find_open_cart(db, owner) if owner else None)


@router.post(
    "/items",
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def add_item(
    body: AddItemRequest,
    request: Request,
    response: Response,
    db: Db,
    clock: ClockDep,
    user: OptionalUser,
    cart_token: CartToken = None,
) -> CartOut:
    """Add a product. Adding one already in the cart raises that line's quantity instead."""
    product = await db.scalar(select(Product).where(Product.id == body.product_id, Product.active))
    if product is None:
        raise ApiError(404, "product_not_found", "We couldn't find that product.")

    if user is not None:
        owner = _Owner(user_id=user.id)
    else:
        token = cart_token if is_token(cart_token) else new_token()
        owner = _Owner(guest_token_hash=sha256_hex(token))
        _set_cart_cookie(request, response, token)  # a visitor's first add, or a fresh expiry

    now = clock.now()
    cart_id = await _open_cart(db, owner, now)
    line = insert(CartItem).values(
        cart_id=cart_id, product_id=product.id, quantity=body.quantity, added_at=now
    )
    line_id = await db.scalar(
        line.on_conflict_do_update(
            constraint="cart_items_one_line_per_variant",
            set_={"quantity": CartItem.quantity + line.excluded.quantity},
            # The cap holds for the sum too, checked in the same statement: no read-then-write
            # race lets two concurrent adds push a line past it.
            where=CartItem.quantity + line.excluded.quantity <= MAX_LINE_QUANTITY,
        ).returning(CartItem.id)
    )
    if line_id is None:
        await db.rollback()
        raise ApiError(
            409,
            "quantity_limit",
            f"You can have at most {MAX_LINE_QUANTITY} of one item in your cart.",
        )
    return await _touched(db, cart_id, now)


async def _remove_line(db: AsyncSession, cart_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    """Delete the line if it is in this cart; whether it was."""
    removed = await db.scalar(
        delete(CartItem)
        .where(CartItem.id == item_id, CartItem.cart_id == cart_id)
        .returning(CartItem.id)
    )
    return removed is not None


async def _touched(db: AsyncSession, cart_id: uuid.UUID, now: datetime) -> CartOut:
    """Record the change on the cart (cart age and activity are fraud features), commit, and
    answer with the new cart."""
    await db.execute(update(Cart).where(Cart.id == cart_id).values(updated_at=now))
    await db.commit()
    return await _cart_view(db, cart_id)


def _line_not_found() -> ApiError:
    return ApiError(404, "cart_item_not_found", "That item is no longer in your cart.")


@router.patch("/items/{item_id}", responses={404: {"model": ErrorResponse}})
async def update_item(
    item_id: uuid.UUID,
    body: UpdateItemRequest,
    db: Db,
    clock: ClockDep,
    user: OptionalUser,
    cart_token: CartToken = None,
) -> CartOut:
    """Set a line's quantity; 0 removes it. Lines are looked up within the caller's own open
    cart, so another cart's line is a 404, the same as one that never existed."""
    owner = _owner(user, cart_token)
    cart_id = await _find_open_cart(db, owner) if owner else None
    if cart_id is None:
        raise _line_not_found()
    if body.quantity == 0:
        found = await _remove_line(db, cart_id, item_id)
    else:
        found = (
            await db.scalar(
                update(CartItem)
                .where(CartItem.id == item_id, CartItem.cart_id == cart_id)
                .values(quantity=body.quantity)
                .returning(CartItem.id)
            )
        ) is not None
    if not found:
        raise _line_not_found()
    return await _touched(db, cart_id, clock.now())


@router.delete("/items/{item_id}")
async def remove_item(
    item_id: uuid.UUID, db: Db, clock: ClockDep, user: OptionalUser, cart_token: CartToken = None
) -> CartOut:
    """Remove a line. Idempotent: removing a line that is already gone (a double click, a retry
    after a timeout) answers with the cart as it is, not an error."""
    owner = _owner(user, cart_token)
    cart_id = await _find_open_cart(db, owner) if owner else None
    if cart_id is None:
        return _EMPTY
    if not await _remove_line(db, cart_id, item_id):
        return await _cart_view(db, cart_id)
    return await _touched(db, cart_id, clock.now())
