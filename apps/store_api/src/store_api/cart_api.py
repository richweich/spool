"""The shopping cart: lines and a promo code. Works for visitors and logged-in users.

A logged-in user's cart is keyed by user_id. A visitor's cart is keyed by the SHA-256 of a random
`spool_cart` cookie, set when their first item is added; GET never creates a cart, so crawlers
leave no rows behind. Logging in merges a visitor's cart into their account (carts.py).

Concurrency rests on the database (see Cart and CartItem in models.py): the partial unique index
allows one open cart per owner, so two first adds racing each other end up in the same cart, and
an identical line bumps its quantity in one atomic upsert instead of a read-then-write.

CSRF: a visitor's cart cookie is ambient too, but SameSite=Lax keeps browsers from sending it on
cross-site POSTs, and the Fetch-Metadata check (csrf.py) refuses those anyway. The synchronizer
token applies once there is a session, as on every other unsafe endpoint.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Cookie, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, delete, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common.schemas import (
    CartItemAdded,
    CartItemAddedEvent,
    CartItemRemoved,
    CartItemRemovedEvent,
    StoreEvent,
)
from store_api import outbox
from store_api.addresses_api import AddressOut
from store_api.auth import CurrentUser, OptionalUser
from store_api.carts import CART_COOKIE, MAX_LINE_QUANTITY, discount_cents, live_promo
from store_api.catalog_api import ProductSummary
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.errors import ApiError, ErrorResponse
from store_api.gift_cards import days_to_pick
from store_api.hashing import sha256_hex
from store_api.models import Address, Cart, CartItem, Product, User
from store_api.net import client_ip
from store_api.orders import cancel_unpaid_order
from store_api.outbox import new_event_id
from store_api.payments import PaymentProvider, Provider
from store_api.ratelimit import Limit, RateLimiter
from store_api.redemption import CODE_MAX, AppliedGiftCard, apply_card, find_card
from store_api.settings import Settings
from store_api.shipping import flower_window, shipping_cents
from store_api.text import UnsafeText, clean_engraving
from store_api.tokens import is_token, new_token

# Long enough that a visitor coming back next week still finds their cart; refreshed on each add.
_CART_COOKIE_MAX_AGE = timedelta(days=30)

router = APIRouter(prefix="/api/cart", tags=["cart"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]
CartToken = Annotated[str | None, Cookie(alias=CART_COOKIE)]


class AddItemRequest(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=MAX_LINE_QUANTITY)
    # For products with personalization "engraving". Cleaned by text.clean_engraving, which says
    # what's wrong in words for the customer; this bound only keeps the input sane.
    engraving: str | None = Field(default=None, max_length=500)


class UpdateItemRequest(BaseModel):
    quantity: int = Field(ge=0, le=MAX_LINE_QUANTITY)  # 0 removes the line


class CartLine(BaseModel):
    id: uuid.UUID
    product: ProductSummary
    engraving: str | None
    quantity: int
    line_total_cents: int
    # False when the product was deactivated after it was added. The line stays visible (the
    # customer should see what happened) but counts toward neither the subtotal nor the badge.
    available: bool


class PromoRequest(BaseModel):
    code: str = Field(min_length=1, max_length=32)


class AppliedPromo(BaseModel):
    code: str
    percent_off: int


class CartOut(BaseModel):
    lines: list[CartLine]
    item_count: int  # the header badge: total quantity of available lines
    subtotal_cents: int  # available lines at current prices
    # Only while the code is live (dates, uses left); a code that lapses stops counting here and
    # at checkout without the customer having to remove it.
    promo: AppliedPromo | None
    discount_cents: int
    items_total_cents: int  # subtotal minus discount; shipping comes with /cart/quote


class QuoteRequest(BaseModel):
    # Everything goes to one saved address (split pairs, two addresses, were cut: ADR-0009).
    # None when nothing ships: a cart of e-gift cards.
    address_id: uuid.UUID | None = None
    # A gift card to pay with. The quote says what it covers; only checkout reserves it.
    gift_card_code: str | None = Field(default=None, min_length=1, max_length=CODE_MAX)


class FlowerWindowOut(BaseModel):
    """The days the flowers can arrive at this address; checkout checks the chosen one again."""

    earliest: date
    latest: date
    delivers_on_sundays: bool


class GiftCardWindowOut(BaseModel):
    """The days to offer for sending e-gift cards later, instead of right after payment."""

    earliest: date
    latest: date


class Quote(BaseModel):
    cart: CartOut
    ship_to: AddressOut | None  # None when nothing ships
    # How many deliveries the order splits into (ADR-0019); shipping_cents covers all of them.
    deliveries: int
    shipping_cents: int
    total_cents: int  # items total plus shipping: what the order costs if nothing changes
    gift_card: AppliedGiftCard | None  # what the code in the request covers of that
    card_amount_cents: int  # the rest, for the payment card; 0 when the gift card covers it all
    # Only when the cart has flowers: the customer picks a date inside it.
    flower_window: FlowerWindowOut | None
    # Only when the cart has gift cards.
    gift_card_window: GiftCardWindowOut | None


@dataclass(frozen=True)
class Delivery:
    """One shipment the order will have: its items, where to, and its flat price (ADR-0010)."""

    kind: Literal["parcel", "flowers"]
    lines: list[CartLine]
    address: Address
    shipping_cents: int


def plan_deliveries(cart: CartOut, address: Address | None) -> list[Delivery]:
    """Split the cart by how its items travel (ADR-0019): a parcel, and the flowers on their
    own, each at the flat price. E-gift cards travel by email: no delivery, and a cart with
    nothing else needs no address. The quote and checkout both use this, so they can't
    disagree."""
    available = [line for line in cart.lines if line.available]
    flowers = [line for line in available if line.product.fulfillment == "flowers"]
    parcel = [line for line in available if line.product.fulfillment == "ship"]
    if not flowers and not parcel:
        return []
    if address is None:
        raise ApiError(400, "address_required", "Choose an address to ship to.")
    fee = shipping_cents(address.country)
    deliveries = []
    if parcel:
        deliveries.append(Delivery("parcel", parcel, address, fee))
    if flowers:
        deliveries.append(Delivery("flowers", flowers, address, fee))
    return deliveries


def gift_card_lines(cart: CartOut) -> list[CartLine]:
    return [line for line in cart.lines if line.available and line.product.fulfillment == "digital"]


async def find_address(
    db: AsyncSession, address_id: uuid.UUID | None, user: User
) -> Address | None:
    if address_id is None:
        return None
    address = await db.scalar(
        select(Address).where(Address.id == address_id, Address.user_id == user.id)
    )
    if address is None:  # someone else's address looks the same as one that doesn't exist
        raise ApiError(404, "address_not_found", "We couldn't find that address.")
    return address


_EMPTY = CartOut(
    lines=[], item_count=0, subtotal_cents=0, promo=None, discount_cents=0, items_total_cents=0
)


@dataclass(frozen=True)
class CartOwner:
    """Who a cart belongs to: exactly one of the two, like the carts_one_owner CHECK."""

    user_id: uuid.UUID | None = None
    guest_token_hash: str | None = None

    def owns(self) -> ColumnElement[bool]:
        if self.user_id is not None:
            return Cart.user_id == self.user_id
        return Cart.guest_token_hash == self.guest_token_hash


def _owner(user: User | None, cart_token: str | None) -> CartOwner | None:
    """The cart owner for this request, or None for a visitor who has no cart yet."""
    if user is not None:
        return CartOwner(user_id=user.id)
    if is_token(cart_token):
        return CartOwner(guest_token_hash=sha256_hex(cart_token))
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


async def find_open_cart(db: AsyncSession, owner: CartOwner) -> uuid.UUID | None:
    cart_id: uuid.UUID | None = await db.scalar(
        select(Cart.id).where(owner.owns(), Cart.status == "open")
    )
    return cart_id


async def _open_cart(db: AsyncSession, owner: CartOwner, now: datetime) -> uuid.UUID:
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
    cart_id = await find_open_cart(db, owner)
    if cart_id is None:  # only if the cart was checked out between the two statements
        raise ApiError(409, "cart_changed", "Your cart just changed. Please try again.")
    return cart_id


def discountable_cents(lines: list[CartLine]) -> int:
    """What a promo code applies to: everything but gift cards. 25% off a $200 card would be
    $50 for free, over and over."""
    return sum(
        line.line_total_cents
        for line in lines
        if line.available and line.product.fulfillment != "digital"
    )


def payable_by_gift_card_cents(cart: CartOut, total_cents: int) -> int:
    """What a gift card may pay for: everything, shipping too, except other gift cards."""
    return total_cents - sum(line.line_total_cents for line in gift_card_lines(cart))


async def cart_view(db: AsyncSession, cart_id: uuid.UUID | None, now: datetime) -> CartOut:
    """The cart priced at `now`. The quote and checkout price it with this same function, so
    what the customer is shown and what an order records can't drift apart."""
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
            engraving=(item.personalization or {}).get("engraving"),
            quantity=item.quantity,
            line_total_cents=item.quantity * product.price_cents,
            available=product.active,
        )
        for item, product in rows
    ]
    available = [line for line in lines if line.available]
    subtotal = sum(line.line_total_cents for line in available)
    discountable = discountable_cents(lines)
    code = await db.scalar(select(Cart.promo_code).where(Cart.id == cart_id))
    promo = await live_promo(db, code, now) if code else None
    discount = discount_cents(discountable, promo.percent_off) if promo else 0
    return CartOut(
        lines=lines,
        item_count=sum(line.quantity for line in available),
        subtotal_cents=subtotal,
        promo=AppliedPromo(code=promo.code, percent_off=promo.percent_off) if promo else None,
        discount_cents=discount,
        items_total_cents=subtotal - discount,
    )


@router.get("")
async def get_cart(
    db: Db, clock: ClockDep, user: OptionalUser, cart_token: CartToken = None
) -> CartOut:
    """The current cart; empty (and never created) for a visitor who hasn't added anything."""
    owner = _owner(user, cart_token)
    cart_id = await find_open_cart(db, owner) if owner else None
    return await cart_view(db, cart_id, clock.now())


@router.post(
    "/items",
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def add_item(
    body: AddItemRequest,
    request: Request,
    response: Response,
    db: Db,
    clock: ClockDep,
    user: OptionalUser,
    provider: Provider,
    cart_token: CartToken = None,
) -> CartOut:
    """Add a product. Adding one already in the cart, with the same engraving, raises that line's
    quantity instead."""
    product = await db.scalar(select(Product).where(Product.id == body.product_id, Product.active))
    if product is None:
        raise ApiError(404, "product_not_found", "We couldn't find that product.")
    engraving = _engraving(body.engraving, product)

    if user is not None:
        owner = CartOwner(user_id=user.id)
    else:
        token = cart_token if is_token(cart_token) else new_token()
        owner = CartOwner(guest_token_hash=sha256_hex(token))
        _set_cart_cookie(request, response, token)  # a visitor's first add, or a fresh expiry

    now = clock.now()
    cart_id = await _open_cart(db, owner, now)
    await _before_change(db, provider, cart_id, now)
    line = insert(CartItem).values(
        cart_id=cart_id,
        product_id=product.id,
        quantity=body.quantity,
        personalization={"engraving": engraving} if engraving else None,
        added_at=now,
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
    line_seen = _Line(product.id, product.category, product.price_cents, body.quantity, engraving)
    _record_change(db, request, user, cart_id, line_seen, body.quantity, now)
    return await _touched(db, cart_id, now)


def _engraving(typed: str | None, product: Product) -> str | None:
    try:
        engraving = clean_engraving(typed or "")
    except UnsafeText as unsafe:
        raise ApiError(400, "engraving_invalid", str(unsafe)) from None
    if engraving is not None and product.personalization != "engraving":
        raise ApiError(400, "engraving_invalid", "This one can't be engraved.")
    return engraving


@dataclass(frozen=True)
class _Line:
    product_id: uuid.UUID
    category: str
    unit_price_cents: int
    quantity: int
    engraving: str | None


async def _locked_line(db: AsyncSession, cart_id: uuid.UUID, item_id: uuid.UUID) -> _Line | None:
    """The line as it is now. Call with the cart locked (_before_change): every change to a
    cart's lines takes that lock first, so the quantity can't move until the commit."""
    row = (
        await db.execute(
            select(
                CartItem.product_id,
                Product.category,
                Product.price_cents,
                CartItem.quantity,
                CartItem.personalization,
            )
            .join(Product, Product.id == CartItem.product_id)
            .where(CartItem.id == item_id, CartItem.cart_id == cart_id)
        )
    ).one_or_none()
    if row is None:
        return None
    product_id, category, price, quantity, personalization = row
    engraving = (personalization or {}).get("engraving")
    return _Line(product_id, category, price, quantity, engraving)


def _record_change(
    db: AsyncSession,
    request: Request,
    user: User | None,
    cart_id: uuid.UUID,
    line: _Line,
    change: int,
    now: datetime,
) -> None:
    """Add the cart event for a change in a line's quantity: positive added, negative removed."""
    if change == 0:
        return
    settings: Settings = request.app.state.settings
    hashes = outbox.hashes(db)
    user_id_hash, actor = hashes.maybe(user.id if user else None), hashes.actor(request, settings)
    event: StoreEvent
    if change > 0:
        added = CartItemAdded(
            cart_id=cart_id,
            user_id_hash=user_id_hash,
            product_id=line.product_id,
            category=line.category,
            quantity=change,
            unit_price_cents=line.unit_price_cents,
            personalized=line.engraving is not None,
            actor=actor,
        )
        event = CartItemAddedEvent(event_id=new_event_id(), event_time=now, payload=added)
    else:
        removed = CartItemRemoved(
            cart_id=cart_id,
            user_id_hash=user_id_hash,
            product_id=line.product_id,
            quantity=-change,
            actor=actor,
        )
        event = CartItemRemovedEvent(event_id=new_event_id(), event_time=now, payload=removed)
    outbox.record(db, event)


async def _remove_line(db: AsyncSession, cart_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    """Delete the line if it is in this cart; whether it was."""
    removed = await db.scalar(
        delete(CartItem)
        .where(CartItem.id == item_id, CartItem.cart_id == cart_id)
        .returning(CartItem.id)
    )
    return removed is not None


async def _before_change(
    db: AsyncSession, provider: PaymentProvider, cart_id: uuid.UUID, now: datetime
) -> None:
    """Lock the cart, and cancel its order that isn't paid yet (ADR-0018): a live order always
    matches its cart, so paying it can't close lines it never charged for. That order's payment
    is canceled at the provider first, and if it turns out paid, the change is refused with
    `order_paid` (ADR-0017). An order in review can't be canceled: `order_in_progress`."""
    await db.execute(select(Cart.id).where(Cart.id == cart_id).with_for_update())
    await cancel_unpaid_order(db, provider, cart_id, now)


async def _touched(db: AsyncSession, cart_id: uuid.UUID, now: datetime) -> CartOut:
    """Record the change on the cart (cart age and activity are fraud features), commit, and
    answer with the new cart."""
    await db.execute(update(Cart).where(Cart.id == cart_id).values(updated_at=now))
    await db.commit()
    return await cart_view(db, cart_id, now)


async def _has_line(db: AsyncSession, cart_id: uuid.UUID, item_id: uuid.UUID) -> bool:
    found = await db.scalar(
        select(CartItem.id).where(CartItem.id == item_id, CartItem.cart_id == cart_id)
    )
    return found is not None


def _line_not_found() -> ApiError:
    return ApiError(404, "cart_item_not_found", "That item is no longer in your cart.")


@router.patch(
    "/items/{item_id}",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def update_item(
    item_id: uuid.UUID,
    body: UpdateItemRequest,
    request: Request,
    db: Db,
    clock: ClockDep,
    user: OptionalUser,
    provider: Provider,
    cart_token: CartToken = None,
) -> CartOut:
    """Set a line's quantity; 0 removes it. Lines are looked up within the caller's own open
    cart, so another cart's line is a 404, the same as one that never existed."""
    owner = _owner(user, cart_token)
    cart_id = await find_open_cart(db, owner) if owner else None
    if cart_id is None or not await _has_line(db, cart_id, item_id):
        raise _line_not_found()
    now = clock.now()
    await _before_change(db, provider, cart_id, now)
    line = await _locked_line(db, cart_id, item_id)
    if line is None:  # removed by another request while this one waited for the lock
        raise _line_not_found()
    if body.quantity == 0:
        await _remove_line(db, cart_id, item_id)
    else:
        await db.execute(
            update(CartItem)
            .where(CartItem.id == item_id, CartItem.cart_id == cart_id)
            .values(quantity=body.quantity)
        )
    _record_change(db, request, user, cart_id, line, body.quantity - line.quantity, now)
    return await _touched(db, cart_id, now)


@router.delete(
    "/items/{item_id}",
    responses={409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
async def remove_item(
    item_id: uuid.UUID,
    request: Request,
    db: Db,
    clock: ClockDep,
    user: OptionalUser,
    provider: Provider,
    cart_token: CartToken = None,
) -> CartOut:
    """Remove a line. Idempotent: removing a line that is already gone (a double click, a retry
    after a timeout) answers with the cart as it is, not an error."""
    owner = _owner(user, cart_token)
    cart_id = await find_open_cart(db, owner) if owner else None
    if cart_id is None:
        return _EMPTY
    now = clock.now()
    if not await _has_line(db, cart_id, item_id):  # nothing changes: the order stays
        return await cart_view(db, cart_id, now)
    await _before_change(db, provider, cart_id, now)
    line = await _locked_line(db, cart_id, item_id)
    if line is None:  # removed by another request while this one waited for the lock
        return await cart_view(db, cart_id, now)
    await _remove_line(db, cart_id, item_id)
    _record_change(db, request, user, cart_id, line, -line.quantity, now)
    return await _touched(db, cart_id, now)


def _promo_failures(request: Request) -> Limit:
    settings: Settings = request.app.state.settings
    return Limit(
        "promo_failures_ip",
        settings.promo_failures_per_ip,
        settings.promo_failures_per_ip_window_seconds,
    )


@router.put(
    "/promo",
    responses={
        400: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def apply_promo(
    body: PromoRequest,
    request: Request,
    db: Db,
    clock: ClockDep,
    user: OptionalUser,
    provider: Provider,
    cart_token: CartToken = None,
) -> CartOut:
    """Apply a promo code to the cart, replacing any code it had. Unknown, expired and used-up
    codes get one answer, and wrong guesses are rate-limited per IP: codes are worth money, so
    guessing them is an enumeration attack."""
    ratelimiter: RateLimiter = request.app.state.ratelimiter
    settings: Settings = request.app.state.settings
    ip = client_ip(request, settings.trusted_proxy_hops)
    limit = _promo_failures(request)
    await ratelimiter.check(limit, ip)

    owner = _owner(user, cart_token)
    cart_id = await find_open_cart(db, owner) if owner else None
    if cart_id is None:
        raise ApiError(409, "cart_empty", "Add something to your cart first.")
    now = clock.now()
    promo = await live_promo(db, body.code, now)
    if promo is None:
        await ratelimiter.hit(limit, ip)
        raise ApiError(400, "promo_invalid", "That code isn't valid.")
    await _before_change(db, provider, cart_id, now)
    await db.execute(update(Cart).where(Cart.id == cart_id).values(promo_code=promo.code))
    return await _touched(db, cart_id, now)


@router.delete("/promo", responses={409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}})
async def remove_promo(
    db: Db, clock: ClockDep, user: OptionalUser, provider: Provider, cart_token: CartToken = None
) -> CartOut:
    """Take the promo code off the cart. Idempotent, like removing a line."""
    owner = _owner(user, cart_token)
    cart_id = await find_open_cart(db, owner) if owner else None
    if cart_id is None:
        return _EMPTY
    now = clock.now()
    if await db.scalar(select(Cart.promo_code).where(Cart.id == cart_id)) is None:
        return await cart_view(db, cart_id, now)  # nothing changes: the order stays
    await _before_change(db, provider, cart_id, now)
    await db.execute(update(Cart).where(Cart.id == cart_id).values(promo_code=None))
    return await _touched(db, cart_id, now)


@router.post(
    "/quote",
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
async def quote(
    body: QuoteRequest, request: Request, db: Db, clock: ClockDep, user: CurrentUser
) -> Quote:
    """What the cart costs shipped to one of the user's addresses, without creating an order.

    The browser never adds up prices: it shows these numbers, and checkout recomputes them the
    same way, so a stale page can't decide what gets charged. POST because the body has a gift
    card code in it, which must not end up in a URL; nothing about the cart changes.
    """
    now = clock.now()
    address = await find_address(db, body.address_id, user)
    cart_id = await find_open_cart(db, CartOwner(user_id=user.id))
    cart = await cart_view(db, cart_id, now)
    if cart_id is None or cart.item_count == 0:
        raise ApiError(409, "cart_empty", "Add something to your cart first.")
    deliveries = plan_deliveries(cart, address)
    shipping = sum(delivery.shipping_cents for delivery in deliveries)
    window = None
    if address and any(delivery.kind == "flowers" for delivery in deliveries):
        found = flower_window(address.country, now.date())
        window = FlowerWindowOut(
            earliest=found.earliest,
            latest=found.latest,
            delivers_on_sundays=found.delivers_on_sundays,
        )
    total = cart.items_total_cents + shipping
    applied = None
    if body.gift_card_code is not None:
        card = await find_card(request, db, clock, user, body.gift_card_code, "checkout")
        applied = await apply_card(
            db,
            card,
            cart_id,
            total_cents=total,
            payable_cents=payable_by_gift_card_cents(cart, total),
        )
    first, last = days_to_pick(now)
    return Quote(
        cart=cart,
        ship_to=AddressOut.model_validate(address, from_attributes=True)
        if address and deliveries
        else None,
        deliveries=len(deliveries),
        shipping_cents=shipping,
        total_cents=total,
        gift_card=applied,
        card_amount_cents=total - (applied.amount_cents if applied else 0),
        flower_window=window,
        gift_card_window=GiftCardWindowOut(earliest=first, latest=last)
        if gift_card_lines(cart)
        else None,
    )
