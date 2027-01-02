"""E-gift cards: bought at checkout, emailed by the worker on the chosen day (S4).

A card is created with its order (`pending`), scheduled when the order is paid, and canceled
with an order that won't happen. **It has no code until its email goes out** (ADR-0021): each
send makes a new one and only the hash of the code that was sent is kept, so there is never a
spendable code in the database, not even for a card due in a month.

The code is random (30^16, about 78 bits), so its plain SHA-256 can't be reversed by guessing,
unlike an email's or a phone number's (hashing.py).
"""

import contextlib
import re
import secrets
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common import schemas as events
from store_api import outbox
from store_api.auth import normalize_email
from store_api.gift_card_ledger import balance_cents, held_cents, lock_card, open_account, take_back
from store_api.hashing import sha256_hex
from store_api.models import Email, GiftCard, Order

DAYS_AHEAD = 365
SEND_AT = time(9, tzinfo=UTC)  # on a chosen day; "today" goes out as soon as it is paid

_PREFIX = "SPOOL"
# No 0/O, 1/I/L or U: easy to read out and type back.
_ALPHABET = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
_GROUPS, _GROUP_SIZE = 4, 4


def new_code() -> str:
    """Like SPOOL-7K3M-Q9TX-2BHV-W4PC. Returned to be emailed, never stored or logged."""
    groups = [
        "".join(secrets.choice(_ALPHABET) for _ in range(_GROUP_SIZE)) for _ in range(_GROUPS)
    ]
    return "-".join([_PREFIX, *groups])


def code_hash(code: str) -> str:
    """What identifies a code. Case, spaces, dashes and the prefix don't matter, so a code
    typed by hand still matches."""
    characters = re.sub(r"[^0-9A-Z]", "", code.upper())
    return sha256_hex(characters.removeprefix(_PREFIX))


async def find_by_code(db: AsyncSession, code: str) -> GiftCard | None:
    """The card this code opens. Only an issued card has a code (a database CHECK)."""
    card: GiftCard | None = await db.scalar(
        select(GiftCard).where(GiftCard.code_hash == code_hash(code))
    )
    return card


def send_at(send_on: date | None, now: datetime) -> datetime:
    """When a card's email is due: now, or the morning of a later day."""
    if send_on is None or send_on <= now.date():
        return now
    return datetime.combine(send_on, SEND_AT)


def days_to_pick(now: datetime) -> tuple[date, date]:
    """The first and last day to offer for a later send. From tomorrow (UTC): today's morning
    may be over, and "now" is its own choice."""
    return now.date() + timedelta(days=1), now.date() + timedelta(days=DAYS_AHEAD)


async def schedule(db: AsyncSession, order_id: uuid.UUID, now: datetime) -> None:
    """The order is paid: queue each card's email for its day. Doesn't commit."""
    cards = await db.execute(
        update(GiftCard)
        .where(GiftCard.order_id == order_id, GiftCard.status == "pending")
        .values(status="scheduled")
        .returning(GiftCard.id, GiftCard.send_at)
    )
    emails = [
        {
            "order_id": order_id,
            "kind": "gift_card",
            "gift_card_id": card_id,
            "created_at": now,
            "send_after": max(due, now),
        }
        for card_id, due in cards
    ]
    if emails:
        await db.execute(
            insert(Email).values(emails).on_conflict_do_nothing(constraint="emails_one_of_each")
        )


async def cancel(db: AsyncSession, order_id: uuid.UUID) -> None:
    """The order won't happen: neither will its cards. Doesn't commit."""
    await db.execute(
        update(GiftCard)
        .where(GiftCard.order_id == order_id, GiftCard.status == "pending")
        .values(status="canceled")
    )


class NothingToVoid(Exception):
    """The card is spent, voided or canceled already, or its order isn't paid."""


async def void(
    db: AsyncSession,
    gift_card_id: uuid.UUID,
    now: datetime,
    reason: Literal["admin", "dispute", "refund"],
) -> tuple[GiftCard, int] | None:
    """Take back what is left of a card, and how much that was. One that wasn't sent yet is
    canceled, and the worker drops its email. None if there is no such card. Doesn't commit.

    Money held by an unpaid order is left alone (ADR-0024): the order may still be paid. If it
    isn't, `gift_card_ledger.release` voids that money too.

    The worker locks the card while it sends the code, so a void either comes first (nothing is
    sent) or waits for the email and takes the money of the card that just went out."""
    card = await lock_card(db, gift_card_id, to_void=True)
    if card is None:
        return None
    if card.status == "scheduled":
        card.status = "canceled"
        return card, card.initial_cents
    balance = await balance_cents(db, card.id)
    if card.voided_at or (balance == 0 and await held_cents(db, card.id) == 0):
        raise NothingToVoid
    card.voided_at = now
    if balance > 0:
        take_back(db, card.id, balance, now)
    payload = events.GiftCardVoided(
        gift_card_id=card.id,
        user_id_hash=outbox.hashes(db).of(await _buyer(db, card)),
        amount_cents=balance,
        reason=reason,
    )
    outbox.record(db, events.GiftCardVoidedEvent(**_envelope(now), payload=payload))
    return card, balance


async def void_bought(
    db: AsyncSession, order_id: uuid.UUID, now: datetime, reason: Literal["dispute", "refund"]
) -> None:
    """The order's money went back, in a dispute or a full refund: void every card it bought
    (ADR-0024, ADR-0030). Doesn't commit.

    This is the one place that locks several cards. Someone who replaces an order paid with one
    of them by an order paid with another, at this very moment, can deadlock with it. Postgres
    then ends one of the two at once: the worker tries its event again, a customer their click."""
    cards = select(GiftCard.id).where(GiftCard.order_id == order_id).order_by(GiftCard.id)
    for card_id in (await db.scalars(cards)).all():
        with contextlib.suppress(NothingToVoid):  # spent, or voided by an admin already
            await void(db, card_id, now, reason)


class CantResend(Exception):
    """`reason`: `on_its_way` (still in the worker's queue), or `nothing_to_send`: its order
    isn't paid, or it is canceled, voided or spent."""

    def __init__(self, reason: Literal["on_its_way", "nothing_to_send"]) -> None:
        super().__init__(reason)
        self.reason = reason


async def resend(db: AsyncSession, gift_card_id: uuid.UUID, now: datetime) -> GiftCard | None:
    """Queue the card's email again, after it got lost or could never be delivered. The worker
    sends it with a new code, and only then does the old one stop working (ADR-0021). It always
    goes to the address the buyer gave: "send it to another address" is what a thief would ask.
    None if there is no such card. Doesn't commit.

    Locks the email, then the card, like the worker."""
    email = await db.scalar(
        select(Email).where(Email.gift_card_id == gift_card_id).with_for_update()
    )
    card = await lock_card(db, gift_card_id)
    if card is None:
        return None
    if email is None or card.status == "canceled" or card.voided_at:
        raise CantResend("nothing_to_send")
    if email.status == "pending":
        raise CantResend("on_its_way")
    if card.status == "issued" and not (
        await balance_cents(db, card.id) or await held_cents(db, card.id)
    ):
        raise CantResend("nothing_to_send")
    email.status = "pending"
    email.attempts = 0
    email.last_error = None
    email.send_after = now
    return card


async def issue(db: AsyncSession, card: GiftCard, code: str, now: datetime) -> None:
    """The email with `code` was sent: from now on this code, and only this one, is the card. The
    first time, that makes the card worth its value (and publishes gift_card.issued); a resend
    only changes the code. Doesn't commit."""
    card.code_hash = code_hash(code)
    card.code_last4 = code[-4:]
    if card.status != "issued":
        card.status = "issued"
        card.issued_at = now
        open_account(db, card, now)
        hashes = outbox.hashes(db)
        payload = events.GiftCardIssued(
            gift_card_id=card.id,
            order_id=card.order_id,
            user_id_hash=hashes.of(await _buyer(db, card)),
            amount_cents=card.initial_cents,
            # Normalized like login emails, so "many accounts send to one inbox" and "the
            # recipient later signs up" both join on the hash.
            recipient_email_hash=hashes.of(normalize_email(card.recipient_email)),
        )
        outbox.record(db, events.GiftCardIssuedEvent(**_envelope(now), payload=payload))


async def _buyer(db: AsyncSession, card: GiftCard) -> uuid.UUID:
    return (await db.execute(select(Order.user_id).where(Order.id == card.order_id))).scalar_one()


def _envelope(now: datetime) -> dict[str, Any]:
    return {"event_id": outbox.new_event_id(), "event_time": now}
