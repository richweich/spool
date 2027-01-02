"""What an admin reads to decide a review (S6): the queue of open reviews, and one review with
everything about its order. Read-only; deciding is `reviews.decide`.

**The queue's order** is one time per review, `due_at`: whichever comes first of the store's
own reject (`decide_by`, ADR-0029) and the day the florist needs flowers confirmed (the delivery
date, less the country's lead days). Flowers for Saturday can't wait for a deadline next week:
approved too late, they arrive late, so they come first.
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common.schemas import BlockKind
from store_api import blocklist
from store_api.models import (
    AuditLogEntry,
    GiftCard,
    Order,
    OrderItem,
    Payment,
    Product,
    Review,
    RiskDecision,
    Shipment,
    User,
)
from store_api.shipping import country

# The customer's other orders shown with a review: enough to see a pattern.
TIMELINE = 10


class QueuedReview(BaseModel):
    order_id: uuid.UUID
    customer_email: str
    opened_at: datetime
    decide_by: datetime  # the store rejects it then (ADR-0029)
    due_at: datetime  # what the queue is sorted by: decide_by, or sooner for flowers
    flowers_on: date | None  # the earliest flower delivery in the order
    total_cents: int
    card_amount_cents: int
    gift_cards_cents: int  # e-gift cards it buys: money that leaves at once when approved
    countries: list[str]  # where it ships
    rules_fired: list[str]
    fallback_used: bool  # PayGuard didn't answer: the store's fallback sent it here (ADR-0028)


class ReviewItem(BaseModel):
    title: str
    quantity: int
    unit_price_cents: int


class ReviewShipment(BaseModel):
    kind: str
    status: str
    recipient_name: str
    city: str
    region: str | None
    country: str
    delivery_date: date | None
    # Other accounts that had something delivered to this address: one address, many accounts
    # is how reshippers and drop addresses look.
    other_accounts_here: int


class ReviewGiftCard(BaseModel):
    initial_cents: int
    recipient_email: str


class ReviewCard(BaseModel):
    brand: str
    country: str | None
    funding: str | None


class ReviewReason(BaseModel):
    rule: str
    detail: str


class ReviewRisk(BaseModel):
    decision: str
    score: float | None
    reasons: list[ReviewReason]
    model_version: str
    fallback_used: bool
    fallback_reason: str | None


class OtherOrder(BaseModel):
    order_id: uuid.UUID
    created_at: datetime
    status: str
    total_cents: int


class ReviewCustomer(BaseModel):
    email: str
    signed_up_at: datetime
    # Newest first, at most TIMELINE, later ones too: a later order may be disputed already.
    other_orders: list[OtherOrder]


class ReviewBlock(BaseModel):
    id: uuid.UUID
    kind: BlockKind
    removed_at: datetime | None


class ReviewDetail(BaseModel):
    order_id: uuid.UUID
    order_status: str
    placed_at: datetime
    ip: str | None
    opened_at: datetime
    decide_by: datetime
    due_at: datetime
    decision: str | None  # None while open
    decided_at: datetime | None
    decided_by: str | None  # the admin's email; None if open, or if the store rejected it
    note: str | None  # the admin's, from the audit log
    subtotal_cents: int
    discount_cents: int
    shipping_cents: int
    gift_card_cents: int  # paid with gift cards
    card_amount_cents: int
    total_cents: int
    items: list[ReviewItem]
    shipments: list[ReviewShipment]
    gift_cards: list[ReviewGiftCard]  # what the order buys
    card: ReviewCard | None  # None: gift cards paid it all
    risk: ReviewRisk | None
    customer: ReviewCustomer
    blockable: list[BlockKind]  # what a reject could block: a card and an address if it had one
    blocks: list[ReviewBlock]  # what rejecting it blocked, removed entries included


def _florist_needs_it_by(shipment: Shipment) -> datetime | None:
    """The start of the day a florist must have the order confirmed (UTC, like the dates)."""
    if shipment.delivery_date is None:
        return None
    day = shipment.delivery_date - timedelta(days=country(shipment.country).flower_lead_days)
    return datetime.combine(day, time.min, UTC)


def due_at(review: Review, shipments: list[Shipment]) -> datetime:
    deadlines = [review.decide_by, *filter(None, map(_florist_needs_it_by, shipments))]
    return min(deadlines)


async def _shipments(
    db: AsyncSession, order_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[Shipment]]:
    found: dict[uuid.UUID, list[Shipment]] = {order_id: [] for order_id in order_ids}
    rows = await db.scalars(
        select(Shipment)
        .where(Shipment.order_id.in_(order_ids))
        .order_by(Shipment.created_at, Shipment.id)
    )
    for shipment in rows:
        found[shipment.order_id].append(shipment)
    return found


async def _risk(db: AsyncSession, order_id: uuid.UUID) -> RiskDecision | None:
    """The decision that sent it to review: the latest for the order (a retry decides again)."""
    return await db.scalar(
        select(RiskDecision)
        .where(RiskDecision.order_id == order_id)
        .order_by(RiskDecision.decided_at.desc(), RiskDecision.id)
        .limit(1)
    )


async def queue(db: AsyncSession) -> list[QueuedReview]:
    """Every open review, the most urgent first. Open reviews are few (the store rejects each
    within 6 days), so all of them, sorted here, where the flower deadline is known."""
    rows = (
        await db.execute(
            select(Review, Order, User.email)
            .join(Order, Order.id == Review.order_id)
            .join(User, User.id == Order.user_id)
            .where(Review.decision.is_(None))
        )
    ).all()
    order_ids = [order.id for _, order, _ in rows]
    shipments = await _shipments(db, order_ids)
    bought = dict(
        (
            await db.execute(
                select(GiftCard.order_id, func.sum(GiftCard.initial_cents))
                .where(GiftCard.order_id.in_(order_ids))
                .group_by(GiftCard.order_id)
            )
        ).all()
    )
    queued = []
    for review, order, email in rows:
        risk = await _risk(db, order.id)
        flowers = [s.delivery_date for s in shipments[order.id] if s.delivery_date is not None]
        queued.append(
            QueuedReview(
                order_id=order.id,
                customer_email=email,
                opened_at=review.opened_at,
                decide_by=review.decide_by,
                due_at=due_at(review, shipments[order.id]),
                flowers_on=min(flowers, default=None),
                total_cents=order.total_cents,
                card_amount_cents=order.card_amount_cents,
                gift_cards_cents=int(bought.get(order.id) or 0),
                countries=sorted({s.country for s in shipments[order.id]}),
                rules_fired=list(risk.rules_fired) if risk else [],
                fallback_used=risk.fallback_used if risk else False,
            )
        )
    return sorted(queued, key=lambda r: (r.due_at, r.opened_at, r.order_id))


async def detail(db: AsyncSession, order_id: uuid.UUID) -> ReviewDetail | None:
    """One review, open or decided, with its order. None if the order was never reviewed."""
    found = (
        await db.execute(
            select(Review, Order, User)
            .join(Order, Order.id == Review.order_id)
            .join(User, User.id == Order.user_id)
            .where(Review.order_id == order_id)
        )
    ).one_or_none()
    if found is None:
        return None
    review, order, customer = found
    shipments = (await _shipments(db, [order.id]))[order.id]
    items = (
        await db.execute(
            select(OrderItem, Product.title)
            .join(Product, Product.id == OrderItem.product_id)
            .where(OrderItem.order_id == order.id)
            .order_by(Product.title, OrderItem.id)
        )
    ).all()
    cards = (
        await db.scalars(
            select(GiftCard)
            .where(GiftCard.order_id == order.id)
            .order_by(GiftCard.created_at, GiftCard.id)
        )
    ).all()
    payment = await db.scalar(select(Payment).where(Payment.order_id == order.id))
    risk = await _risk(db, order.id)
    decided_by = (
        await db.scalar(select(User.email).where(User.id == review.decided_by))
        if review.decided_by
        else None
    )
    note = await db.scalar(
        select(AuditLogEntry.note)
        .where(
            AuditLogEntry.target_id == order.id,
            AuditLogEntry.action.in_(("review.approve", "review.reject")),
        )
        .order_by(AuditLogEntry.at.desc())
        .limit(1)
    )
    others = (
        await db.scalars(
            select(Order)
            .where(Order.user_id == customer.id, Order.id != order.id)
            .order_by(Order.created_at.desc(), Order.id)
            .limit(TIMELINE)
        )
    ).all()
    return ReviewDetail(
        order_id=order.id,
        order_status=order.status,
        placed_at=order.created_at,
        ip=None if order.ip is None else str(order.ip),
        opened_at=review.opened_at,
        decide_by=review.decide_by,
        due_at=due_at(review, list(shipments)),
        decision=review.decision,
        decided_at=review.decided_at,
        decided_by=decided_by,
        note=note,
        subtotal_cents=order.subtotal_cents,
        discount_cents=order.discount_cents,
        shipping_cents=order.shipping_cents,
        gift_card_cents=order.gift_card_cents,
        card_amount_cents=order.card_amount_cents,
        total_cents=order.total_cents,
        items=[
            ReviewItem(title=title, quantity=item.quantity, unit_price_cents=item.unit_price_cents)
            for item, title in items
        ],
        shipments=[
            ReviewShipment(
                kind=s.kind,
                status=s.status,
                recipient_name=s.recipient_name,
                city=s.city,
                region=s.region,
                country=s.country,
                delivery_date=s.delivery_date,
                other_accounts_here=await _other_accounts_at(db, s.address_hash, customer.id),
            )
            for s in shipments
        ],
        gift_cards=[
            ReviewGiftCard(initial_cents=c.initial_cents, recipient_email=c.recipient_email)
            for c in cards
        ],
        card=None
        if payment is None
        else ReviewCard(
            brand=payment.card_brand, country=payment.card_country, funding=payment.card_funding
        ),
        risk=None
        if risk is None
        else ReviewRisk(
            decision=risk.decision,
            score=risk.score,
            reasons=[ReviewReason(**reason) for reason in risk.reasons],
            model_version=risk.model_version,
            fallback_used=risk.fallback_used,
            fallback_reason=risk.fallback_reason,
        ),
        customer=ReviewCustomer(
            email=customer.email,
            signed_up_at=customer.created_at,
            other_orders=[
                OtherOrder(
                    order_id=o.id,
                    created_at=o.created_at,
                    status=o.status,
                    total_cents=o.total_cents,
                )
                for o in others
            ],
        ),
        blockable=list(await blocklist.blockable(db, order)),
        blocks=[
            ReviewBlock(id=b.id, kind=b.kind, removed_at=b.removed_at)  # type: ignore[arg-type]
            for b in await blocklist.of_order(db, order.id)
        ],
    )


async def _other_accounts_at(db: AsyncSession, address_hash: str, user_id: uuid.UUID) -> int:
    count = await db.scalar(
        select(func.count(func.distinct(Order.user_id)))
        .join(Shipment, Shipment.order_id == Order.id)
        .where(Shipment.address_hash == address_hash, Order.user_id != user_id)
    )
    return int(count or 0)
