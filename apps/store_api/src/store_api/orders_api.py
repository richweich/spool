"""Paying for an order: `POST /api/orders/{id}/pay`, after checkout created it in
`pending_payment`.

The browser sends a ConfirmationToken (Stripe.js made it from the card; we never see the
number). The store asks the provider what card it is, then charges the order's
`card_amount_cents`, an amount computed at checkout and never sent by the browser.

Two steps (ADR-0015). First the order's one payment is created on the provider's side and saved
as `pending`, before any card is charged. Then the card is charged on that payment. If the
charge's answer is lost (a timeout), the webhook still finds the payment, and the customer's
retry, with the same card or another, charges the same payment: an earlier attempt that went
through is reported, never charged twice.

Paying is the order's only way out of `pending_payment` (besides being replaced by a new
checkout), and the order row is locked while the card is charged: two concurrent `/pay`
requests for one order can't both charge it. The second waits, then finds the order no longer
payable. `payments.order_id` is unique as a second line of defense.
"""

import uuid
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from store_api import risk
from store_api.auth import CurrentUser
from store_api.checkout_api import OrderItemOut
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.devices import device_id
from store_api.errors import ApiError, ErrorResponse
from store_api.hashing import keyed_hash, sha256_hex
from store_api.models import (
    IDEMPOTENCY_KEY_MAX_LENGTH,
    IDEMPOTENCY_KEY_TTL_HOURS,
    GiftCard,
    IdempotencyKey,
    Order,
    OrderItem,
    Payment,
    Product,
    Shipment,
)
from store_api.net import client_ip
from store_api.orders import end_unpaid_order, lock_cart_and_order, provider_errors, settle
from store_api.payments import Capture, CardPreview, PaymentProvider, PaymentStatus, Provider
from store_api.ratelimit import Limit, RateLimiter
from store_api.risk import Risk
from store_api.settings import Settings

router = APIRouter(prefix="/api/orders", tags=["orders"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]


config_router = APIRouter(prefix="/api/payments", tags=["orders"])


class PaymentsConfig(BaseModel):
    provider: Literal["stripe", "fake"]
    # Stripe's publishable key, for Stripe.js in the browser. Public by design; None for fake.
    publishable_key: str | None


@config_router.get("/config")
async def payments_config(request: Request, provider: Provider) -> PaymentsConfig:
    """How the browser collects the card: Stripe's Payment Element, or the fake provider's test
    tokens. Read at runtime, so the web build doesn't bake in a key."""
    settings: Settings = request.app.state.settings
    return PaymentsConfig(
        provider=provider.name,
        publishable_key=settings.stripe_publishable_key if provider.name == "stripe" else None,
    )


class PayRequest(BaseModel):
    # The payment card. Left out when a gift card covers the whole order (card_amount_cents 0).
    confirmation_token: str | None = Field(default=None, min_length=1, max_length=255)


PayStatus = Literal["paid", "in_review", "requires_action", "declined"]


class PayOut(BaseModel):
    order_id: uuid.UUID
    status: PayStatus
    # Only for requires_action: the browser hands it to Stripe.js, which runs 3D Secure.
    client_secret: str | None = None
    message: str


_MESSAGES: dict[PayStatus, str] = {
    "paid": "Order placed.",
    # Neutral on purpose: the customer isn't told why, or that a fraud check is involved.
    "in_review": "We're confirming your order.",
    "requires_action": "Your bank wants to confirm it's you.",
    # The same words for every decline reason: a specific one ("insufficient funds") tells a
    # card tester which stolen cards are real.
    "declined": "Your card was declined. Try another card.",
}
_ORDER_STATUS: dict[PaymentStatus, PayStatus] = {
    "succeeded": "paid",
    "authorized": "in_review",
    "requires_action": "requires_action",
    "declined": "declined",
}


class ShipmentOut(BaseModel):
    """Where one box goes, as copied at checkout (the saved address may have changed since)."""

    id: uuid.UUID
    status: str
    recipient_name: str
    line1: str
    line2: str | None
    city: str
    region: str | None
    postal_code: str
    country: str
    shipping_cents: int
    is_gift: bool
    gift_message: str | None
    hide_prices: bool
    kind: Literal["parcel", "flowers"]
    delivery_date: date | None  # flowers only


class GiftCardOut(BaseModel):
    """A gift card as its buyer sees it: never the code, which only the recipient gets.

    `voided`: issued, then what was left taken back (an admin, a dispute, a full refund). The
    table keeps such a card `issued` with a `voided_at`; the buyer sees the one word."""

    id: uuid.UUID
    status: Literal["pending", "scheduled", "issued", "canceled", "voided"]
    initial_cents: int
    recipient_email: str
    send_at: datetime
    code_last4: str | None

    @classmethod
    def of(cls, card: GiftCard) -> "GiftCardOut":
        out = cls.model_validate(card, from_attributes=True)
        return out.model_copy(update={"status": "voided"}) if card.voided_at else out


class OrderDetailOut(BaseModel):
    id: uuid.UUID
    status: str
    created_at: datetime
    items: list[OrderItemOut]
    shipments: list[ShipmentOut]  # none for an order of e-gift cards
    gift_cards: list[GiftCardOut]
    subtotal_cents: int
    promo_code: str | None
    discount_cents: int
    shipping_cents: int
    total_cents: int
    gift_card_cents: int
    card_amount_cents: int
    currency: str


@router.get("/{order_id}", responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}})
async def get_order(order_id: uuid.UUID, db: Db, user: CurrentUser) -> OrderDetailOut:
    """One of the customer's orders, as it was sold: snapshot prices and address, current status.

    The checkout page polls this after 3D Secure, until the webhook has settled the order.
    Someone else's order is "not found", the same answer as a missing one: an order ID tells
    nobody whether it exists.
    """
    order = await db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
    if order is None:
        raise ApiError(404, "order_not_found", "We couldn't find that order.")
    items = (
        await db.execute(
            select(OrderItem, Product.title)
            .join(Product, Product.id == OrderItem.product_id)
            .where(OrderItem.order_id == order.id)
            .order_by(Product.title)
        )
    ).all()
    shipments = (
        await db.scalars(
            select(Shipment).where(Shipment.order_id == order.id).order_by(Shipment.created_at)
        )
    ).all()
    cards = (
        await db.scalars(
            select(GiftCard)
            .where(GiftCard.order_id == order.id)
            .order_by(GiftCard.created_at, GiftCard.id)
        )
    ).all()
    return OrderDetailOut(
        id=order.id,
        status=order.status,
        created_at=order.created_at,
        items=[
            OrderItemOut(
                product_id=item.product_id,
                title=title,
                engraving=(item.personalization or {}).get("engraving"),
                quantity=item.quantity,
                unit_price_cents=item.unit_price_cents,
            )
            for item, title in items
        ],
        shipments=[ShipmentOut.model_validate(s, from_attributes=True) for s in shipments],
        gift_cards=[GiftCardOut.of(c) for c in cards],
        subtotal_cents=order.subtotal_cents,
        promo_code=order.promo_code,
        discount_cents=order.discount_cents,
        shipping_cents=order.shipping_cents,
        total_cents=order.total_cents,
        gift_card_cents=order.gift_card_cents,
        card_amount_cents=order.card_amount_cents,
        currency=order.currency,
    )


@router.post(
    "/{order_id}/pay",
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def pay(
    order_id: uuid.UUID,
    body: PayRequest,
    request: Request,
    db: Db,
    clock: ClockDep,
    user: CurrentUser,
    provider: Provider,
    risk_service: Risk,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PayOut:
    """Charge the card for an order waiting for payment. An order a gift card covers completely
    has nothing to charge: it is paid here too, without a card or the payment provider.

    `paid` closes the cart. `declined` ends the order and gives back its promo code use; the
    customer checks out again to retry (ADR-0011). `requires_action` means 3D Secure: the
    browser completes it and the payment webhook finishes the order.

    Every attempt is first decided by PayGuard, or by the fallback when PayGuard doesn't answer
    (`risk.py`, ADR-0028). `block` declines the order without charging anything. `review`
    holds the card's money instead of taking it (manual capture) and puts the order
    `in_review` (`orders.py`); the review decides later.
    """
    # Idempotency-Key: a retry with the same key gets the first answer back instead of a 409
    # (the app resends when a response is lost). The parsed body is hashed, not the raw bytes,
    # so the same JSON with different spacing is the same request.
    if idempotency_key is not None and not (
        1 <= len(idempotency_key) <= IDEMPOTENCY_KEY_MAX_LENGTH
    ):
        raise ApiError(
            400,
            "invalid_idempotency_key",
            f"Idempotency-Key must be 1 to {IDEMPOTENCY_KEY_MAX_LENGTH} characters.",
        )
    await _limit_attempts(request, user.id)
    request_hash = sha256_hex("\n".join([request.method, request.url.path, body.model_dump_json()]))
    now = clock.now()
    token = body.confirmation_token

    locked = await _payable_order(db, order_id, user.id, idempotency_key, request_hash, now)
    if isinstance(locked, PayOut):
        return locked
    order = locked
    settings: Settings = request.app.state.settings
    if order.card_amount_cents == 0:
        decided = await risk.decide(db, risk_service, request, settings, order, None, now)
        if decided.decision.decision == "block":
            return await _blocked(db, provider, order, user.id, idempotency_key, request_hash, now)
        # Paid spends the gift card money the order holds; in review keeps it reserved.
        outcome: Literal["paid", "in_review"] = (
            "in_review" if decided.decision.decision == "review" else "paid"
        )
        await settle(db, order, outcome, now)
        response = PayOut(order_id=order.id, status=outcome, message=_MESSAGES[outcome])
        await _save_answer(db, user.id, idempotency_key, request_hash, response, now)
        await db.commit()
        return response
    if token is None:
        raise ApiError(400, "payment_card_required", "Enter a card to pay for this order.")
    with provider_errors():
        card = await provider.card_preview(token)
    # Between seeing the card and charging it: a blocked attempt never reaches the card network.
    decided = await risk.decide(db, risk_service, request, settings, order, card, now)
    if decided.decision.decision == "block":
        return await _blocked(db, provider, order, user.id, idempotency_key, request_hash, now)

    payment = await db.scalar(select(Payment).where(Payment.order_id == order.id))
    if payment is None:
        # Step 1: the order's one payment on the provider's side, saved before any card is
        # charged. The same key always returns the same payment, so a retry after a failure
        # here finds it again.
        with provider_errors():
            provider_payment_id = await provider.create_payment(
                amount_cents=order.card_amount_cents,
                currency=order.currency,
                order_id=order.id,
                idempotency_key=f"payment-{order.id}",
            )
        payment = Payment(
            order_id=order.id,
            provider=provider.name,
            provider_payment_id=provider_payment_id,
            status="pending",
            amount_cents=order.card_amount_cents,
            currency=order.currency,
            **_card_columns(card, request),
            created_at=now,
        )
        db.add(payment)
        # Committed now, so it survives a lost answer in step 2. That ends the order lock:
        # take it again and re-check, since another request may have paid in between.
        await db.commit()
        locked = await _payable_order(db, order_id, user.id, idempotency_key, request_hash, now)
        if isinstance(locked, PayOut):
            return locked
        order = locked
        await db.refresh(payment)

    # Step 2: charge the card on that payment, holding the order lock. Or, in review, only hold
    # the money (manual capture): the review takes it or lets it go.
    capture: Capture = "manual" if decided.decision.decision == "review" else "automatic"
    with provider_errors():
        result = await provider.confirm(
            provider_payment_id=payment.provider_payment_id,
            confirmation_token=token,
            capture=capture,
        )
    if not result.earlier_attempt:  # this card was tried: it's the payment's card now
        for column, value in _card_columns(card, request).items():
            setattr(payment, column, value)
    payment.status = result.status
    payment.decline_code = result.decline_code
    payment.captured_at = now if result.status == "succeeded" else None
    if result.status == "authorized":
        payment.authorized_at = payment.authorized_at or now
    status = _ORDER_STATUS[result.status]
    await settle(db, order, status, now)  # pending_payment is checked above, so always allowed
    response = PayOut(
        order_id=order.id,
        status=status,
        client_secret=result.client_secret,
        message=_MESSAGES[status],
    )
    await _save_answer(db, user.id, idempotency_key, request_hash, response, now)
    await db.commit()
    return response


async def _blocked(
    db: AsyncSession,
    provider: PaymentProvider,
    order: Order,
    user_id: uuid.UUID,
    idempotency_key: str | None,
    request_hash: str,
    now: datetime,
) -> PayOut:
    """PayGuard blocked this attempt: decline the order without charging, and tell the customer
    no more than a bank decline would (a fraudster learns nothing about which rule fired).

    An earlier attempt may have left a payment open at the provider (its charge got no answer):
    it is canceled there first, and if it turns out to have gone through, the order is paid
    after all and the customer told so, like any cancel (ADR-0017)."""
    payment = await db.scalar(
        select(Payment).where(
            Payment.order_id == order.id, Payment.status.in_(("pending", "requires_action"))
        )
    )
    status: Literal["paid", "declined"] = "declined"
    if payment is None:
        await settle(db, order, "declined", now)
    else:
        with provider_errors():
            outcome = await end_unpaid_order(db, provider, order, now)
        status = "paid" if outcome == "succeeded" else "declined"
    response = PayOut(order_id=order.id, status=status, message=_MESSAGES[status])
    await _save_answer(db, user_id, idempotency_key, request_hash, response, now)
    await db.commit()
    return response


async def _save_answer(
    db: AsyncSession,
    user_id: uuid.UUID,
    idempotency_key: str | None,
    request_hash: str,
    response: PayOut,
    now: datetime,
) -> None:
    """Keep the answer for a retry with the same Idempotency-Key. Doesn't commit."""
    if idempotency_key is None:
        return
    # An expired row with this key would block the insert (unique per user and key).
    await db.execute(
        delete(IdempotencyKey).where(
            IdempotencyKey.user_id == user_id, IdempotencyKey.key == idempotency_key
        )
    )
    db.add(
        IdempotencyKey(
            user_id=user_id,
            key=idempotency_key,
            request_hash=request_hash,
            response_status=200,
            response_body=response.model_dump(mode="json"),
            created_at=now,
        )
    )


async def _limit_attempts(request: Request, user_id: uuid.UUID) -> None:
    """Card testing runs many stolen cards through this endpoint, so every attempt counts, per
    customer, device and IP (a tester switches accounts, then clears cookies, then IPs). Counted
    before any database work, like the login limits. While Redis is down the counts move into
    this process instead of being skipped (ADR-0016)."""
    settings: Settings = request.app.state.settings
    ratelimiter: RateLimiter = request.app.state.ratelimiter
    window = settings.pay_attempts_window_seconds
    for limit, identifier in (
        (Limit("pay_user", settings.pay_attempts_per_user, window, "local"), str(user_id)),
        (
            Limit("pay_device", settings.pay_attempts_per_device, window, "local"),
            device_id(request),
        ),
        (
            Limit("pay_ip", settings.pay_attempts_per_ip, window, "local"),
            client_ip(request, settings.trusted_proxy_hops),
        ),
    ):
        await ratelimiter.hit(limit, identifier)


async def _payable_order(
    db: AsyncSession,
    order_id: uuid.UUID,
    user_id: uuid.UUID,
    idempotency_key: str | None,
    request_hash: str,
    now: datetime,
) -> Order | PayOut:
    """Lock the customer's order and check it can be paid. A retry whose Idempotency-Key was
    already answered gets that answer back instead."""
    order = await lock_cart_and_order(db, order_id, user_id)
    if order is None:
        raise ApiError(404, "order_not_found", "We couldn't find that order.")
    # Before the status check: by the time a retry holds the order lock, the first request has
    # committed, so its order is no longer pending_payment and only the saved answer is right.
    if idempotency_key is not None:
        fresh_after = now - timedelta(hours=IDEMPOTENCY_KEY_TTL_HOURS)
        saved = await db.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.user_id == user_id,
                IdempotencyKey.key == idempotency_key,
                IdempotencyKey.created_at > fresh_after,
            )
        )
        if saved is not None:
            if saved.request_hash != request_hash:
                raise ApiError(
                    409,
                    "idempotency_key_reused",
                    "This Idempotency-Key was already used for a different request.",
                )
            return PayOut.model_validate(saved.response_body)  # the first answer, as it was
    if order.status == "canceled":
        raise ApiError(
            409,
            "order_canceled",
            "This order was canceled before it was paid. Check your cart and place it again.",
        )
    if order.status != "pending_payment":
        raise ApiError(409, "order_not_payable", "This order can't be paid now. Check your orders.")
    return order


def _card_columns(card: CardPreview, request: Request) -> dict[str, str | None]:
    settings: Settings = request.app.state.settings
    return {
        "card_brand": card.brand,
        "card_country": card.country,
        "card_funding": card.funding,
        "card_fingerprint_hash": (
            keyed_hash(settings.identifier_hmac_key.get_secret_value(), card.fingerprint)
            if card.fingerprint
            else None
        ),
    }
