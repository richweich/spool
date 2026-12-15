"""Paying for an order: `POST /api/orders/{id}/pay`, after checkout created it in
`pending_payment`.

The browser sends a ConfirmationToken (Stripe.js made it from the card; we never see the
number). The store asks the provider what card it is, then confirms the payment for the order's
`card_amount_cents`, an amount computed at checkout and never sent by the browser.

Paying is the order's only way out of `pending_payment` (besides being replaced by a new
checkout), and the order row is locked while the provider is called: two concurrent `/pay`
requests for one order can't both charge it. The second waits, then finds the order no longer
payable. `payments.order_id` is unique as a second line of defense.
"""

import uuid
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.auth import CurrentUser
from store_api.checkout_api import OrderItemOut
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.errors import ApiError, ErrorResponse
from store_api.hashing import keyed_hash, sha256_hex
from store_api.models import (
    IDEMPOTENCY_KEY_MAX_LENGTH,
    IDEMPOTENCY_KEY_TTL_HOURS,
    IdempotencyKey,
    Order,
    OrderItem,
    Payment,
    Product,
    Shipment,
)
from store_api.orders import settle
from store_api.payments import (
    InvalidPaymentToken,
    PaymentProvider,
    PaymentProviderUnavailable,
    PaymentStatus,
)
from store_api.settings import Settings

router = APIRouter(prefix="/api/orders", tags=["orders"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]


def get_payment_provider(request: Request) -> PaymentProvider:
    provider: PaymentProvider = request.app.state.payment_provider
    return provider


Provider = Annotated[PaymentProvider, Depends(get_payment_provider)]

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
    confirmation_token: str = Field(min_length=1, max_length=255)


PayStatus = Literal["paid", "requires_action", "declined"]


class PayOut(BaseModel):
    order_id: uuid.UUID
    status: PayStatus
    # Only for requires_action: the browser hands it to Stripe.js, which runs 3D Secure.
    client_secret: str | None = None
    message: str


_MESSAGES: dict[PayStatus, str] = {
    "paid": "Order placed.",
    "requires_action": "Your bank wants to confirm it's you.",
    # The same words for every decline reason: a specific one ("insufficient funds") tells a
    # card tester which stolen cards are real.
    "declined": "Your card was declined. Try another card.",
}
_ORDER_STATUS: dict[PaymentStatus, PayStatus] = {
    "succeeded": "paid",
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


class OrderDetailOut(BaseModel):
    id: uuid.UUID
    status: str
    created_at: datetime
    items: list[OrderItemOut]
    shipments: list[ShipmentOut]  # one in S2; two for split gifts in S3
    subtotal_cents: int
    promo_code: str | None
    discount_cents: int
    shipping_cents: int
    total_cents: int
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
    return OrderDetailOut(
        id=order.id,
        status=order.status,
        created_at=order.created_at,
        items=[
            OrderItemOut(
                product_id=item.product_id,
                title=title,
                quantity=item.quantity,
                unit_price_cents=item.unit_price_cents,
            )
            for item, title in items
        ],
        shipments=[ShipmentOut.model_validate(s, from_attributes=True) for s in shipments],
        subtotal_cents=order.subtotal_cents,
        promo_code=order.promo_code,
        discount_cents=order.discount_cents,
        shipping_cents=order.shipping_cents,
        total_cents=order.total_cents,
        currency=order.currency,
    )


@router.post(
    "/{order_id}/pay",
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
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
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PayOut:
    """Charge the card for an order waiting for payment.

    `paid` closes the cart. `declined` ends the order and gives back its promo code use; the
    customer checks out again to retry (ADR-0011). `requires_action` means 3D Secure: the
    browser completes it and the payment webhook finishes the order.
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
    request_hash = sha256_hex("\n".join([request.method, request.url.path, body.model_dump_json()]))
    now = clock.now()
    order = await db.scalar(
        select(Order).where(Order.id == order_id, Order.user_id == user.id).with_for_update()
    )
    if order is None:
        raise ApiError(404, "order_not_found", "We couldn't find that order.")
    # Before the status check: by the time a retry holds the order lock, the first request has
    # committed, so its order is no longer pending_payment and only the saved answer is right.
    if idempotency_key is not None:
        fresh_after = now - timedelta(hours=IDEMPOTENCY_KEY_TTL_HOURS)
        saved = await db.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.user_id == user.id,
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
    if order.status != "pending_payment":
        raise ApiError(409, "order_not_payable", "This order can't be paid now. Check your orders.")

    try:
        card = await provider.card_preview(body.confirmation_token)
        # S6: the risk decision goes here, between seeing the card and charging it.
        result = await provider.confirm(
            confirmation_token=body.confirmation_token,
            amount_cents=order.card_amount_cents,
            currency=order.currency,
            order_id=order.id,
            # One payment per order on the provider's side too: a retry after a timeout finds
            # the payment the first attempt made instead of creating another.
            idempotency_key=f"order-{order.id}",
        )
    except InvalidPaymentToken:
        raise ApiError(
            400, "invalid_payment_token", "Your card details expired. Enter them again."
        ) from None
    except PaymentProviderUnavailable:
        raise ApiError(
            503,
            "payment_unavailable",
            "We couldn't reach our payment provider. Try again in a moment.",
        ) from None

    settings: Settings = request.app.state.settings
    fingerprint_hash = (
        keyed_hash(settings.identifier_hmac_key.get_secret_value(), card.fingerprint)
        if card.fingerprint
        else None
    )
    db.add(
        Payment(
            order_id=order.id,
            provider=provider.name,
            provider_payment_id=result.provider_payment_id,
            status=result.status,
            amount_cents=order.card_amount_cents,
            currency=order.currency,
            card_brand=card.brand,
            card_country=card.country,
            card_funding=card.funding,
            card_fingerprint_hash=fingerprint_hash,
            decline_code=result.decline_code,
            created_at=now,
            captured_at=now if result.status == "succeeded" else None,
        )
    )
    status = _ORDER_STATUS[result.status]
    await settle(db, order, status, now)  # pending_payment is checked above, so always allowed
    response = PayOut(
        order_id=order.id,
        status=status,
        client_secret=result.client_secret,
        message=_MESSAGES[status],
    )
    if idempotency_key is not None:
        # An expired row with this key would block the insert (unique per user and key).
        await db.execute(
            delete(IdempotencyKey).where(
                IdempotencyKey.user_id == user.id, IdempotencyKey.key == idempotency_key
            )
        )
        db.add(
            IdempotencyKey(
                user_id=user.id,
                key=idempotency_key,
                request_hash=request_hash,
                response_status=200,
                response_body=response.model_dump(mode="json"),
                created_at=now,
            )
        )
    await db.commit()
    return response
