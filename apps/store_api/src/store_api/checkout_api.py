"""Checkout: turn the cart into an order in `pending_payment`. Payment is a separate step
(`POST /orders/{id}/pay`), so nothing here talks to Stripe.

Every number is computed here, from the database, with the same function the quote uses
(`cart_view`): the browser only says where the order goes. The order snapshots what was sold
(order_items: prices) and where it goes (shipments: the address), so later price changes or a
deleted address don't rewrite history.

The cart stays `open` (ADR-0011): an order is one attempt to pay for it, and a declined customer
keeps their basket. The cart is closed when an order is paid. At most one order per cart is live
(the `orders_one_live_per_cart` index), so checking out again first cancels the previous
attempt if it isn't paid yet, on the payment provider's side too (ADR-0017): the customer's
earlier attempt may have been charged even though they never heard back.
"""

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.addresses_api import AddressOut
from store_api.auth import CurrentUser
from store_api.cart_api import (
    CartOut,
    CartOwner,
    Delivery,
    cart_view,
    find_open_cart,
    plan_deliveries,
)
from store_api.carts import discount_cents, reserve_promo_use
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.devices import touch_device
from store_api.errors import ApiError, ErrorResponse
from store_api.models import GIFT_MESSAGE_MAX, Address, Cart, Order, OrderItem, Shipment
from store_api.net import stored_client_ip
from store_api.orders import cancel_unpaid_order
from store_api.payments import Provider
from store_api.settings import Settings
from store_api.shipping import country, flower_window
from store_api.text import UnsafeText, clean_text

CURRENCY = "USD"  # the store prices in US dollars only (ADR-0010)

router = APIRouter(prefix="/api/cart", tags=["checkout"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]


GIFT_MESSAGE_MAX_LINES = 6


class Gift(BaseModel):
    """Sent to someone else: the address is theirs (saved in the buyer's address book, so a
    partner abroad is picked again next time), with a card and a packing slip without prices."""

    # Cleaned (text.clean_text): None when left empty.
    message: str | None = Field(default=None, max_length=GIFT_MESSAGE_MAX * 2)
    hide_prices: bool = False

    @field_validator("message")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return clean_text(value, max_length=GIFT_MESSAGE_MAX, max_lines=GIFT_MESSAGE_MAX_LINES)
        except UnsafeText as unsafe:
            # A custom error, so the field's message is just this (no "Value error, " prefix).
            raise PydanticCustomError("unsafe_text", str(unsafe)) from None


class CheckoutRequest(BaseModel):
    # One shipment to one saved address, as for the quote.
    address_id: uuid.UUID
    # The total from the quote the customer saw. If anything moved since (a price, a promo code
    # running out), checkout refuses instead of charging an amount they never saw.
    expected_total_cents: int = Field(ge=0)
    # None: for me. Doesn't change the price, so the quote doesn't need it.
    gift: Gift | None = None
    # Required when the cart has flowers, inside the quote's flower_window; refused otherwise.
    delivery_date: date | None = None


class OrderItemOut(BaseModel):
    product_id: uuid.UUID
    title: str
    engraving: str | None
    quantity: int
    unit_price_cents: int


class OrderOut(BaseModel):
    id: uuid.UUID
    status: str
    items: list[OrderItemOut]
    ship_to: AddressOut
    gift: Gift | None
    delivery_date: date | None  # the flowers', when there are any
    subtotal_cents: int
    promo_code: str | None
    discount_cents: int
    shipping_cents: int
    total_cents: int
    currency: str


def _check_delivery_date(
    day: date | None, deliveries: list[Delivery], country_code: str, now: datetime
) -> None:
    """Flowers need a day inside their window (the quote showed it); nothing else takes one."""
    has_flowers = any(delivery.kind == "flowers" for delivery in deliveries)
    if not has_flowers:
        if day is not None:
            raise ApiError(400, "delivery_date_invalid", "Only flowers have a delivery date.")
        return
    if day is None:
        raise ApiError(400, "delivery_date_invalid", "Choose a delivery date for your flowers.")
    window = flower_window(country_code, now.date())
    problem = window.problem(day, country(country_code).in_sentence)
    if problem is not None:
        raise ApiError(400, "delivery_date_invalid", problem)


def _dollars(cents: int) -> str:
    return f"${cents // 100:,}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def _priced_items(cart: CartOut) -> list[OrderItemOut]:
    return [
        OrderItemOut(
            product_id=line.product.id,
            title=line.product.title,
            engraving=line.engraving,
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
    body: CheckoutRequest,
    request: Request,
    db: Db,
    clock: ClockDep,
    user: CurrentUser,
    provider: Provider,
) -> OrderOut:
    """Create an order for the cart, shipped to one of the user's addresses, waiting for payment.

    Checking out again (back button, a second tab, a changed address, "Place order" after an
    error) replaces an order that isn't paid yet, so the newest attempt is the one that gets
    paid. If the one it replaces turns out to be paid already, checkout says so instead (409).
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
        # Before reading the cart: this may commit (and lock the cart again), see its docstring.
        await cancel_unpaid_order(db, provider, cart_id, now)
    cart = await cart_view(db, cart_id, now)
    items = _priced_items(cart)
    if cart_id is None or not items:
        raise ApiError(409, "cart_empty", "Add something to your cart first.")
    deliveries = plan_deliveries(cart, address.country)
    _check_delivery_date(body.delivery_date, deliveries, address.country, now)

    discount = 0
    promo_code: str | None = None
    if cart.promo is not None:
        percent_off = await reserve_promo_use(db, cart.promo.code, now)
        if percent_off is None:  # its last use went to someone else since the cart was read
            await db.rollback()
            raise ApiError(
                409,
                "promo_unavailable",
                "Your promo code just ran out. Check your total and try again.",
            )
        discount = discount_cents(cart.subtotal_cents, percent_off)
        promo_code = cart.promo.code
    shipping = sum(delivery.shipping_cents for delivery in deliveries)
    total = cart.subtotal_cents - discount + shipping
    if total != body.expected_total_cents:
        # Undoes this attempt: its promo use, and the replaced order's cancellation unless the
        # provider was involved (that part is already committed).
        await db.rollback()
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
    await db.flush()  # the order's id, for its shipments and items
    # One shipment per delivery, all to the one address, each with the gift's card (ADR-0019).
    shipment_of: dict[uuid.UUID, uuid.UUID] = {}  # product -> the shipment it travels in
    for delivery in deliveries:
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
            shipping_cents=delivery.shipping_cents,
            created_at=now,
            is_gift=body.gift is not None,
            gift_message=body.gift.message if body.gift else None,
            hide_prices=body.gift.hide_prices if body.gift else False,
            kind=delivery.kind,
            delivery_date=body.delivery_date if delivery.kind == "flowers" else None,
        )
        db.add(shipment)
        await db.flush()
        shipment_of.update((line.product.id, shipment.id) for line in delivery.lines)
    db.add_all(
        OrderItem(
            order_id=order.id,
            product_id=item.product_id,
            shipment_id=shipment_of[item.product_id],
            quantity=item.quantity,
            unit_price_cents=item.unit_price_cents,
            personalization={"engraving": item.engraving} if item.engraving else None,
        )
        for item in items
    )
    await db.commit()
    return OrderOut(
        id=order.id,
        status="pending_payment",
        items=items,
        ship_to=AddressOut.model_validate(address, from_attributes=True),
        gift=body.gift,
        delivery_date=body.delivery_date,
        subtotal_cents=cart.subtotal_cents,
        promo_code=order.promo_code,
        discount_cents=discount,
        shipping_cents=shipping,
        total_cents=total,
        currency=CURRENCY,
    )
