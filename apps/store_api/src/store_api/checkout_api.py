"""Checkout: turn the cart into an order in `pending_payment`. Payment is a separate step
(`POST /orders/{id}/pay`), so nothing here talks to Stripe.

Every number is computed here, from the database, with the same function the quote uses
(`cart_view`): the browser only says where the order goes. The order snapshots what was sold
(order_items: prices) and where it goes (shipments: the address), so later price changes or a
deleted address don't rewrite history.

The cart stays `open` (ADR-0011): an order is one attempt to pay for it, and a declined customer
keeps their basket. The cart is closed when an order is paid. At most one order per cart is live
(the `orders_one_live_per_cart` index), so checking out again first cancels the previous
attempt if it is still waiting for payment.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.addresses_api import AddressOut
from store_api.auth import CurrentUser
from store_api.cart_api import CartOut, CartOwner, cart_view, find_open_cart
from store_api.carts import discount_cents, normalize_promo_code
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.devices import touch_device
from store_api.errors import ApiError, ErrorResponse
from store_api.models import Address, Cart, Order, OrderItem, PromoCode, Shipment
from store_api.net import stored_client_ip
from store_api.settings import Settings
from store_api.shipping import shipping_cents

CURRENCY = "USD"  # the store prices in US dollars only (ADR-0010)

router = APIRouter(prefix="/api/cart", tags=["checkout"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]


class CheckoutRequest(BaseModel):
    # One shipment to one saved address, as for the quote; S3 turns this into shipments.
    address_id: uuid.UUID
    # The total from the quote the customer saw. If anything moved since (a price, a promo code
    # running out), checkout refuses instead of charging an amount they never saw.
    expected_total_cents: int = Field(ge=0)


class OrderItemOut(BaseModel):
    product_id: uuid.UUID
    title: str
    quantity: int
    unit_price_cents: int


class OrderOut(BaseModel):
    id: uuid.UUID
    status: str
    items: list[OrderItemOut]
    ship_to: AddressOut
    subtotal_cents: int
    promo_code: str | None
    discount_cents: int
    shipping_cents: int
    total_cents: int
    currency: str


async def _reserve_promo(db: AsyncSession, code: str, now: datetime) -> int | None:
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


async def _cancel_waiting_order(db: AsyncSession, cart_id: uuid.UUID) -> None:
    """Free the cart for a new attempt: cancel its order that is still waiting for payment, and
    give back the promo use it held. An order further along (paying, in review, paid) can't be
    replaced, and checking out again is refused instead."""
    canceled = (
        await db.execute(
            update(Order)
            .where(Order.cart_id == cart_id, Order.status == "pending_payment")
            .values(status="canceled")
            .returning(Order.promo_code)
        )
    ).all()
    for (code,) in canceled:
        if code:
            await db.execute(
                update(PromoCode).where(PromoCode.code == code).values(used=PromoCode.used - 1)
            )
    live = await db.scalar(
        select(Order.id).where(
            Order.cart_id == cart_id, Order.status.not_in(("declined", "canceled"))
        )
    )
    if live is not None:
        raise ApiError(
            409, "order_in_progress", "This cart is already being paid for. Check your orders."
        )


def _dollars(cents: int) -> str:
    return f"${cents // 100:,}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def _priced_items(cart: CartOut) -> list[OrderItemOut]:
    return [
        OrderItemOut(
            product_id=line.product.id,
            title=line.product.title,
            quantity=line.quantity,
            unit_price_cents=line.product.price_cents,
        )
        for line in cart.lines
        if line.available  # a deactivated product stays in the cart but isn't sold
    ]


@router.post(
    "/checkout",
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    },
)
async def checkout(
    body: CheckoutRequest, request: Request, db: Db, clock: ClockDep, user: CurrentUser
) -> OrderOut:
    """Create an order for the cart, shipped to one of the user's addresses, waiting for payment.

    Checking out again (back button, a second tab, a changed address) replaces an order that is
    still waiting for payment, so the newest attempt is the one that gets paid.
    """
    now = clock.now()
    address = await db.scalar(
        select(Address).where(Address.id == body.address_id, Address.user_id == user.id)
    )
    if address is None:
        raise ApiError(404, "address_not_found", "We couldn't find that address.")

    cart_id = await find_open_cart(db, CartOwner(user_id=user.id))
    if cart_id is not None:
        # Serializes checkouts of this cart (double clicks, two tabs) and holds off cart edits
        # until this transaction commits, so the order matches the cart it was priced from.
        await db.execute(select(Cart.id).where(Cart.id == cart_id).with_for_update())
    cart = await cart_view(db, cart_id, now)
    items = _priced_items(cart)
    if cart_id is None or not items:
        raise ApiError(409, "cart_empty", "Add something to your cart first.")

    await _cancel_waiting_order(db, cart_id)

    discount = 0
    promo_code: str | None = None
    if cart.promo is not None:
        percent_off = await _reserve_promo(db, cart.promo.code, now)
        if percent_off is None:  # its last use went to someone else since the cart was read
            await db.rollback()
            raise ApiError(
                409,
                "promo_unavailable",
                "Your promo code just ran out. Check your total and try again.",
            )
        discount = discount_cents(cart.subtotal_cents, percent_off)
        promo_code = cart.promo.code
    shipping = shipping_cents(address.country)
    total = cart.subtotal_cents - discount + shipping
    if total != body.expected_total_cents:
        await db.rollback()  # the canceled attempt and the promo use too: nothing happened
        raise ApiError(
            409,
            "total_changed",
            f"Your total is now {_dollars(total)}. Check it and place your order again.",
        )

    settings: Settings = request.app.state.settings
    order = Order(
        user_id=user.id,
        cart_id=cart_id,
        subtotal_cents=cart.subtotal_cents,
        shipping_cents=shipping,
        discount_cents=discount,
        total_cents=total,
        card_amount_cents=total,  # gift cards (S4) will pay part of it
        currency=CURRENCY,
        promo_code=promo_code,
        device_id=await touch_device(db, request, clock),
        ip=stored_client_ip(request, settings.trusted_proxy_hops),
        created_at=now,
    )
    db.add(order)
    await db.flush()  # the order's id, for its shipment and items
    shipment = Shipment(
        order_id=order.id,
        recipient_name=address.name,
        line1=address.line1,
        line2=address.line2,
        city=address.city,
        region=address.region,
        postal_code=address.postal_code,
        country=address.country,
        address_hash=address.normalized_hash,
        shipping_cents=shipping,
        created_at=now,
    )
    db.add(shipment)
    await db.flush()
    db.add_all(
        OrderItem(
            order_id=order.id,
            product_id=item.product_id,
            shipment_id=shipment.id,
            quantity=item.quantity,
            unit_price_cents=item.unit_price_cents,
        )
        for item in items
    )
    await db.commit()
    return OrderOut(
        id=order.id,
        status="pending_payment",
        items=items,
        ship_to=AddressOut.model_validate(address, from_attributes=True),
        subtotal_cents=cart.subtotal_cents,
        promo_code=order.promo_code,
        discount_cents=discount,
        shipping_cents=shipping,
        total_cents=total,
        currency=CURRENCY,
    )
