"""What only an admin can do, under `/api/admin`. Pages come one at a time: the review queue and
the blocklist (S6).

The router checks the role, so no endpoint here can forget to. Whatever changes something writes
its `audit_log` row in the same transaction: no change without its record, and no record of a
change that didn't happen.

Nobody becomes an admin through the API: `store-api-make-admin` does it, for whoever can already
reach the database.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common.schemas import BlockKind
from store_api import blocklist
from store_api.admin_reviews import QueuedReview, ReviewDetail, detail, queue
from store_api.auth import AdminUser, admin_user
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.errors import ApiError, ErrorResponse
from store_api.gift_card_ledger import balance_cents, held_cents
from store_api.gift_cards import CantResend, NothingToVoid, resend, void
from store_api.models import AUDIT_NOTE_MAX, AuditLogEntry, Email, GiftCard
from store_api.orders import lock_cart_and_order, provider_errors
from store_api.payments import Provider
from store_api.reviews import Decision, Ended, NotInReview, decide

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(admin_user)],
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]

_PAGE = 50

GiftCardStatus = Literal["pending", "scheduled", "issued", "canceled"]
EmailStatus = Literal["pending", "sent", "failed", "canceled"]


class AdminGiftCard(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID  # the order that bought it
    status: GiftCardStatus
    code_last4: str | None  # none until its email is sent
    recipient_email: str
    initial_cents: int
    balance_cents: int
    held_cents: int  # reserved by orders that aren't paid yet
    created_at: datetime
    issued_at: datetime | None
    voided_at: datetime | None
    # Its email: `failed` never reached a mail server and can be sent again. None until paid.
    email_status: EmailStatus | None


class AdminRequest(BaseModel):
    # Why, for whoever reads the audit log later.
    note: Annotated[str, StringConstraints(strip_whitespace=True)] = Field(
        min_length=1, max_length=AUDIT_NOTE_MAX
    )


class ReviewDecision(AdminRequest):
    decision: Decision
    # A reject only: what to put on the blocklist too (ADR-0031). The page ticks card and user.
    block: list[BlockKind] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def _only_a_reject_blocks(self) -> Self:
        if self.decision == "approve" and self.block:
            raise ValueError("only a reject blocks")
        return self


class DecidedReview(BaseModel):
    order_id: uuid.UUID
    decision: Decision
    # Usually what was decided. Not always: an approved order whose hold ran out is canceled
    # (nothing left to take), and a rejected one whose money was already taken is paid.
    order_status: Ended
    blocked: list[BlockKind]  # blocked now, whether by this reject or an earlier one


class VoidedGiftCard(BaseModel):
    # Now. What `gift_card.held_cents` says is voided later, unless those orders are paid.
    voided_cents: int
    gift_card: AdminGiftCard


async def _shown(db: AsyncSession, card: GiftCard) -> AdminGiftCard:
    return AdminGiftCard.model_validate(
        {
            "id": card.id,
            "order_id": card.order_id,
            "status": card.status,
            "code_last4": card.code_last4,
            "recipient_email": card.recipient_email,
            "initial_cents": card.initial_cents,
            "balance_cents": await balance_cents(db, card.id),
            "held_cents": await held_cents(db, card.id),
            "created_at": card.created_at,
            "issued_at": card.issued_at,
            "voided_at": card.voided_at,
            "email_status": await db.scalar(
                select(Email.status).where(Email.gift_card_id == card.id)
            ),
        }
    )


@router.get("/gift-cards")
async def gift_cards(
    db: Db,
    last4: Annotated[str | None, Query(min_length=4, max_length=4)] = None,
    status: GiftCardStatus | None = None,
) -> list[AdminGiftCard]:
    """The newest cards, to find the one a customer writes about. Nobody can look up a whole
    code: only its last four characters are kept (ADR-0021)."""
    query = select(GiftCard).order_by(GiftCard.created_at.desc(), GiftCard.id).limit(_PAGE)
    if last4 is not None:
        query = query.where(GiftCard.code_last4 == last4.upper())
    if status is not None:
        query = query.where(GiftCard.status == status)
    return [await _shown(db, card) for card in await db.scalars(query)]


@router.post(
    "/gift-cards/{gift_card_id}/void",
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def void_gift_card(
    gift_card_id: uuid.UUID, body: AdminRequest, db: Db, clock: ClockDep, admin: AdminUser
) -> VoidedGiftCard:
    """Take back what is left on a card, or stop one that wasn't sent yet. What was already spent
    stays spent, and money held by an unpaid order is only taken once that order ends unpaid."""
    now = clock.now()
    try:
        voided = await void(db, gift_card_id, now, "admin")
    except NothingToVoid:
        raise ApiError(
            409, "nothing_to_void", "There's nothing on this gift card to take back."
        ) from None
    if voided is None:
        raise ApiError(404, "gift_card_not_found", "There's no such gift card.")
    card, cents = voided
    db.add(
        AuditLogEntry(
            at=now, actor_id=admin.id, action="gift_card.void", target_id=card.id, note=body.note
        )
    )
    await db.flush()  # the answer reads the ledger as it is now
    shown = await _shown(db, card)
    await db.commit()
    return VoidedGiftCard(voided_cents=cents, gift_card=shown)


@router.post(
    "/gift-cards/{gift_card_id}/resend",
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def resend_gift_card(
    gift_card_id: uuid.UUID, body: AdminRequest, db: Db, clock: ClockDep, admin: AdminUser
) -> AdminGiftCard:
    """Send a lost gift card again, to the same address, with a new code. The old code stops
    working when the new one is sent, within seconds."""
    now = clock.now()
    try:
        card = await resend(db, gift_card_id, now)
    except CantResend as refused:
        if refused.reason == "on_its_way":
            message = "This gift card's email is already waiting to be sent."
        else:
            message = "There's nothing on this gift card to send."
        raise ApiError(409, refused.reason, message) from None
    if card is None:
        raise ApiError(404, "gift_card_not_found", "There's no such gift card.")
    db.add(
        AuditLogEntry(
            at=now, actor_id=admin.id, action="gift_card.resend", target_id=card.id, note=body.note
        )
    )
    await db.flush()
    shown = await _shown(db, card)
    await db.commit()
    return shown


@router.get("/reviews")
async def open_reviews(db: Db) -> list[QueuedReview]:
    """Orders waiting for a person, the most urgent first: by `due_at`, the store's own reject
    at the deadline or sooner for flowers (admin_reviews.py)."""
    return await queue(db)


@router.get("/reviews/{order_id}", responses={404: {"model": ErrorResponse}})
async def review(order_id: uuid.UUID, db: Db) -> ReviewDetail:
    """One review, open or decided, with what an admin decides on: the order, where it goes,
    the card, PayGuard's reasons, and the customer's earlier orders."""
    found = await detail(db, order_id)
    if found is None:
        raise ApiError(404, "review_not_found", "There's no review for this order.")
    return found


@router.post(
    "/reviews/{order_id}/decision",
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def decide_review(
    order_id: uuid.UUID,
    body: ReviewDecision,
    db: Db,
    clock: ClockDep,
    admin: AdminUser,
    provider: Provider,
) -> DecidedReview:
    """Approve an order held for review (take the held money, confirm and ship it) or reject it
    (release the hold, cancel it and give back what it held), and block what the reviewer
    ticked. Once: a decided review is 409."""
    now = clock.now()
    order = await lock_cart_and_order(db, order_id)
    if order is None:
        raise ApiError(404, "order_not_found", "There's no such order.")
    try:  # before the provider is asked: a bad request changes nothing
        await blocklist.check_blockable(db, order, body.block)
    except blocklist.NotBlockable as error:
        raise ApiError(
            409, "nothing_to_block", f"This order has nothing to block for: {error}."
        ) from None
    try:
        with provider_errors():
            ended = await decide(db, provider, order, body.decision, admin.id, now)
    except NotInReview:
        raise ApiError(409, "not_in_review", "This order isn't waiting for a review.") from None
    db.add(
        AuditLogEntry(
            at=now,
            actor_id=admin.id,
            action=f"review.{body.decision}",
            target_id=order.id,
            note=body.note,
        )
    )
    blocked = await blocklist.block(db, order, body.block, admin.id, body.note, now)
    await db.commit()
    return DecidedReview(
        order_id=order.id, decision=body.decision, order_status=ended, blocked=blocked
    )


@router.get("/blocklist")
async def blocked(db: Db) -> list[blocklist.BlockedEntry]:
    """Everything PayGuard blocks now, the newest first (ADR-0031)."""
    return await blocklist.active(db)


@router.post(
    "/blocklist/{entry_id}/removal",
    status_code=204,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def remove_block(
    entry_id: uuid.UUID, body: AdminRequest, db: Db, clock: ClockDep, admin: AdminUser
) -> None:
    """Take an entry off the blocklist: a reviewer got it wrong, or a household shared the
    device. PayGuard lets it through again once its copy has the change, within seconds."""
    try:
        await blocklist.remove(db, entry_id, admin.id, body.note, clock.now())
    except blocklist.NoSuchEntry:
        raise ApiError(404, "block_not_found", "There's no such blocklist entry.") from None
    except blocklist.AlreadyRemoved:
        raise ApiError(409, "block_removed", "Someone removed this entry already.") from None
    await db.commit()
