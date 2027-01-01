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
from datetime import date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common import schemas as events
from store_api import outbox
from store_api.addresses_api import AddressOut
from store_api.auth import CurrentUser
from store_api.cart_api import (
    CartOut,
    CartOwner,
    Delivery,
    cart_view,
    discountable_cents,
    find_address,
    find_open_cart,
    gift_card_lines,
    payable_by_gift_card_cents,
    plan_deliveries,
)
from store_api.carts import discount_cents, reserve_promo_use
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.devices import touch_device
from store_api.errors import ApiError, ErrorResponse
from store_api.gift_card_ledger import NotEnoughBalance, reserve
from store_api.gift_cards import days_to_pick, send_at
from store_api.models import (
    GIFT_MESSAGE_MAX,
    SENDER_NAME_MAX,
    Cart,
    GiftCard,
    Order,
    OrderItem,
    Shipment,
)
from store_api.net import stored_client_ip
from store_api.orders import cancel_unpaid_order
from store_api.outbox import new_event_id
from store_api.payments import Provider
from store_api.redemption import CODE_MAX, apply_card, find_card
from store_api.settings import Settings
from store_api.shipping import country, flower_window
from store_api.text import UnsafeText, clean_text

CURRENCY = "USD"  # the store prices in US dollars only (ADR-0010)

router = APIRouter(prefix="/api/cart", tags=["checkout"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]


GIFT_MESSAGE_MAX_LINES = 6


def _clean_gift_message(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return clean_text(value, max_length=GIFT_MESSAGE_MAX, max_lines=GIFT_MESSAGE_MAX_LINES)
    except UnsafeText as unsafe:
        # A custom error, so the field's message is just this (no "Value error, " prefix).
        raise PydanticCustomError("unsafe_text", str(unsafe)) from None


class Gift(BaseModel):
    """Sent to someone else: the address is theirs (saved in the buyer's address book, so a
    partner abroad is picked again next time), with a card and a packing slip without prices."""

    # Cleaned (text.clean_text): None when left empty.
    message: str | None = Field(default=None, max_length=GIFT_MESSAGE_MAX * 2)
    hide_prices: bool = False

    _clean_message = field_validator("message")(_clean_gift_message)


class GiftCardDelivery(BaseModel):
    """Who the order's e-gift cards are emailed to: one person, like its one address."""

    recipient_email: EmailStr
    sender_name: str = Field(max_length=SENDER_NAME_MAX * 2)
    message: str | None = Field(default=None, max_length=GIFT_MESSAGE_MAX * 2)
    # None: right after payment. Otherwise a day from the quote's gift_card_window.
    send_on: date | None = None

    @field_validator("sender_name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        try:
            name = clean_text(value, max_length=SENDER_NAME_MAX, max_lines=1)
        except UnsafeText as unsafe:
            raise PydanticCustomError("unsafe_text", str(unsafe)) from None
        if name is None:
            raise PydanticCustomError("missing", "Enter your name, so they know who it's from.")
        return name

    _clean_message = field_validator("message")(_clean_gift_message)


class PayWithGiftCard(BaseModel):
    """A gift card that pays for the order, or for part of it."""

    code: str = Field(min_length=1, max_length=CODE_MAX)
    # What the quote said it covers. Like the total: if the card was used elsewhere since,
    # checkout refuses instead of charging the payment card more than the customer saw.
    expected_cents: int = Field(gt=0)


class CheckoutRequest(BaseModel):
    # One saved address, as for the quote; None when nothing ships.
    address_id: uuid.UUID | None = None
    # The total from the quote the customer saw. If anything moved since (a price, a promo code
    # running out), checkout refuses instead of charging an amount they never saw.
    expected_total_cents: int = Field(ge=0)
    # None: for me. Doesn't change the price, so the quote doesn't need it.
    gift: Gift | None = None
    # Required when the cart has flowers, inside the quote's flower_window; refused otherwise.
    delivery_date: date | None = None
    # Required when the cart has e-gift cards; refused otherwise.
    gift_cards: GiftCardDelivery | None = None
    pay_with_gift_card: PayWithGiftCard | None = None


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
    ship_to: AddressOut | None  # None when nothing ships
    gift: Gift | None
    delivery_date: date | None  # the flowers', when there are any
    gift_cards: GiftCardDelivery | None
    subtotal_cents: int
    promo_code: str | None
    discount_cents: int
    shipping_cents: int
    total_cents: int
    gift_card_cents: int  # paid by gift card: reserved now, spent when the order is paid
    card_amount_cents: int  # what /pay charges the payment card; 0 when nothing is left
    currency: str


def _check_gift_cards(details: GiftCardDelivery | None, cart: CartOut, now: datetime) -> None:
    if not gift_card_lines(cart):
        if details is not None:
            raise ApiError(400, "gift_cards_invalid", "There is no gift card in your cart.")
        return
    if details is None:
        raise ApiError(400, "gift_cards_invalid", "Say who the gift card is for.")
    # Today is fine too: the day may have turned since the page showed the window.
    last = days_to_pick(now)[1]
    if details.send_on is not None and not now.date() <= details.send_on <= last:
        raise ApiError(
            400, "gift_cards_invalid", "Gift cards can be sent from today up to a year ahead."
        )


def _check_delivery_date(day: date | None, deliveries: list[Delivery], now: datetime) -> None:
    """Flowers need a day inside their window (the quote showed it); nothing else takes one."""
    flowers = next((delivery for delivery in deliveries if delivery.kind == "flowers"), None)
    if flowers is None:
        if day is not None:
            raise ApiError(400, "delivery_date_invalid", "Only flowers have a delivery date.")
        return
    if day is None:
        raise ApiError(400, "delivery_date_invalid", "Choose a delivery date for your flowers.")
    code = flowers.address.country
    problem = flower_window(code, now.date()).problem(day, country(code).in_sentence)
    if problem is not None:
        raise ApiError(400, "delivery_date_invalid", problem)


def _gift_card_changed() -> ApiError:
    # The same code as a changed total: the page's answer to both is a fresh quote.
    return ApiError(
        409,
        "total_changed",
        "What your gift card covers just changed. Check your total and place your order again.",
    )


def _dollars(cents: int) -> str:
    return f"${cents // 100:,}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def _record_order_created(
    db: AsyncSession,
    request: Request,
    order: Order,
    cart: CartOut,
    shipments: list[Shipment],
    shipment_of: dict[uuid.UUID, uuid.UUID],
) -> None:
    """Add order.created, as it was stored, to the checkout's transaction."""
    settings: Settings = request.app.state.settings
    hashes = outbox.hashes(db)
    payload = events.OrderCreated(
        order_id=order.id,
        cart_id=order.cart_id,
        user_id_hash=hashes.of(order.user_id),
        currency=order.currency,
        subtotal_cents=order.subtotal_cents,
        shipping_cents=order.shipping_cents,
        discount_cents=order.discount_cents,
        gift_card_cents=order.gift_card_cents,
        total_cents=order.total_cents,
        card_amount_cents=order.card_amount_cents,
        promo_code_used=order.promo_code is not None,
        is_gift=any(shipment.is_gift for shipment in shipments),
        items=tuple(
            events.OrderItem(
                product_id=line.product.id,
                category=line.product.category,
                quantity=line.quantity,
                unit_price_cents=line.product.price_cents,
                personalized=line.engraving is not None,
                shipment_id=shipment_of.get(line.product.id),
            )
            for line in cart.lines
            if line.available  # as _priced_items: what the order sells
        ),
        shipments=tuple(
            events.OrderShipment.model_validate(  # validated, as kind is a str column
                {
                    "shipment_id": shipment.id,
                    "kind": shipment.kind,
                    "country": shipment.country,
                    "address_hash": shipment.address_hash,
                    "is_gift": shipment.is_gift,
                    "delivery_date": shipment.delivery_date,
                }
            )
            for shipment in shipments
        ),
        actor=hashes.actor(request, settings),
    )
    event = events.OrderCreatedEvent(
        event_id=new_event_id(), event_time=order.created_at, payload=payload
    )
    outbox.record(db, event)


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
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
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
    address = await find_address(db, body.address_id, user)
    paying = body.pay_with_gift_card
    gift_card = (
        await find_card(request, db, clock, user, paying.code, "checkout") if paying else None
    )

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
    deliveries = plan_deliveries(cart, address)
    _check_delivery_date(body.delivery_date, deliveries, now)
    _check_gift_cards(body.gift_cards, cart, now)
    gift = body.gift if deliveries else None  # a card in the box needs a box

    discount = 0
    promo_code: str | None = None
    discountable = discountable_cents(cart.lines)
    if cart.promo is not None and discountable:  # nothing to discount: don't use up the code
        percent_off = await reserve_promo_use(db, cart.promo.code, now)
        if percent_off is None:  # its last use went to someone else since the cart was read
            await db.rollback()
            raise ApiError(
                409,
                "promo_unavailable",
                "Your promo code just ran out. Check your total and try again.",
            )
        discount = discount_cents(discountable, percent_off)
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

    gift_card_cents = 0
    if paying and gift_card:
        applied = await apply_card(
            db,
            gift_card,
            cart_id,
            total_cents=total,
            payable_cents=payable_by_gift_card_cents(cart, total),
        )
        gift_card_cents = applied.amount_cents
        if gift_card_cents != paying.expected_cents:
            await db.rollback()
            raise _gift_card_changed()

    settings: Settings = request.app.state.settings
    order = Order(
        user_id=user.id,
        cart_id=cart_id,
        subtotal_cents=cart.subtotal_cents,
        shipping_cents=shipping,
        discount_cents=discount,
        total_cents=total,
        gift_card_cents=gift_card_cents,
        card_amount_cents=total - gift_card_cents,
        currency=CURRENCY,
        promo_code=promo_code,
        device_id=await touch_device(db, request, clock),
        ip=stored_client_ip(request, settings.trusted_proxy_hops),
        created_at=now,
        pay_by=now + timedelta(minutes=settings.unpaid_order_timeout_minutes),
    )
    db.add(order)
    await db.flush()  # the order's id, for its shipments and items
    if gift_card:
        try:
            await reserve(db, gift_card.id, order.id, gift_card_cents, now)
        except NotEnoughBalance:  # another order got to it since it was read above
            await db.rollback()
            raise _gift_card_changed() from None
    # One shipment per delivery, all to the one address, each with the gift's card (ADR-0019).
    shipment_of: dict[uuid.UUID, uuid.UUID] = {}  # product -> the shipment it travels in
    shipments: list[Shipment] = []
    for delivery in deliveries:
        to = delivery.address
        shipment = Shipment(
            order_id=order.id,
            recipient_name=to.name,
            line1=to.line1,
            line2=to.line2,
            city=to.city,
            region=to.region,
            postal_code=to.postal_code,
            country=to.country,
            address_hash=to.normalized_hash,
            shipping_cents=delivery.shipping_cents,
            created_at=now,
            is_gift=gift is not None,
            gift_message=gift.message if gift else None,
            hide_prices=gift.hide_prices if gift else False,
            kind=delivery.kind,
            delivery_date=body.delivery_date if delivery.kind == "flowers" else None,
        )
        db.add(shipment)
        shipments.append(shipment)
        await db.flush()
        shipment_of.update((line.product.id, shipment.id) for line in delivery.lines)
    db.add_all(
        OrderItem(
            order_id=order.id,
            product_id=item.product_id,
            shipment_id=shipment_of.get(item.product_id),  # none for an e-gift card
            quantity=item.quantity,
            unit_price_cents=item.unit_price_cents,
            personalization={"engraving": item.engraving} if item.engraving else None,
        )
        for item in items
    )
    if details := body.gift_cards:
        db.add_all(
            GiftCard(
                order_id=order.id,
                initial_cents=line.product.price_cents,
                recipient_email=details.recipient_email,
                sender_name=details.sender_name,
                message=details.message,
                send_at=send_at(details.send_on, now),
                created_at=now,
            )
            for line in gift_card_lines(cart)
            for _ in range(line.quantity)  # each card has its own code
        )
    _record_order_created(db, request, order, cart, shipments, shipment_of)
    await db.commit()
    return OrderOut(
        id=order.id,
        status="pending_payment",
        items=items,
        ship_to=AddressOut.model_validate(address, from_attributes=True)
        if address and deliveries
        else None,
        gift=gift,
        delivery_date=body.delivery_date,
        gift_cards=body.gift_cards,
        subtotal_cents=cart.subtotal_cents,
        promo_code=order.promo_code,
        discount_cents=discount,
        shipping_cents=shipping,
        total_cents=total,
        gift_card_cents=order.gift_card_cents,
        card_amount_cents=order.card_amount_cents,
        currency=CURRENCY,
    )
