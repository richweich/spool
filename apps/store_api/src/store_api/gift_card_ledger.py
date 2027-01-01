"""The gift card ledger: every cent a card gained or lost, one row each, never changed.

A card's balance is the sum of its rows. There is no balance column to update, so there is
nothing to update wrongly, and a balance that looks off can be read back row by row (ADR-0022).

What each kind of entry means (the database checks the signs):

    issue    +50.00  the code was emailed: the card is worth something from now on
    reserve  -30.00  held for an order that isn't paid yet
    release  +30.00  the hold ended: the order failed, or is about to spend it
    spend    -30.00  the order was paid
    void     -20.00  taken back by an admin or after a dispute

A paid order releases its hold and spends the same amount, together. So the sum is always what
can be used right now, `spend` adds up to what was really redeemed, and reserve plus release is
what is still held.

Reading a balance and then writing an entry is only safe while the card's row is locked
(`lock_card`). No constraint can check that a sum of rows stays above zero, so the lock is what
stops two orders from spending the same money.
"""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common import schemas as events
from store_api import outbox
from store_api.models import GiftCard, GiftCardEntry, Order

_HOLDS = ("reserve", "release")  # for one order, these add up to minus what it still holds


async def balance_cents(db: AsyncSession, gift_card_id: uuid.UUID) -> int:
    """What the card can pay for now. 0 until it is issued."""
    total = await db.scalar(
        select(func.coalesce(func.sum(GiftCardEntry.amount_cents), 0)).where(
            GiftCardEntry.gift_card_id == gift_card_id
        )
    )
    return int(total or 0)


def open_account(db: AsyncSession, card: GiftCard, now: datetime) -> None:
    """The first entry: the card was issued, with its full value. Doesn't commit."""
    db.add(
        GiftCardEntry(gift_card_id=card.id, kind="issue", amount_cents=card.initial_cents, at=now)
    )


async def lock_card(
    db: AsyncSession, gift_card_id: uuid.UUID, *, to_void: bool = False
) -> GiftCard | None:
    """The card as it is now, locked until the transaction ends. Whoever takes money off a card,
    or changes its status, does this before reading.

    key_share=True is FOR NO KEY UPDATE: it still makes two reservations wait for each other,
    but not for a transaction that only added an entry (whose foreign key check shares the
    card's row). With a plain FOR UPDATE, two checkouts that each release an old hold on this
    card and then reserve would wait for each other: a deadlock.

    `to_void` is that FOR UPDATE: a void must wait for a `release` that isn't committed yet, and
    hold off the next one until it can see that the card is voided. It can't cause that deadlock:
    a void locks one card and waits for nothing while it holds it (but see
    `gift_cards.void_bought`).
    """
    card: GiftCard | None = await db.scalar(
        select(GiftCard)
        .where(GiftCard.id == gift_card_id)
        .with_for_update(key_share=not to_void)
        .execution_options(populate_existing=True)
    )
    return card


class NotEnoughBalance(Exception):
    def __init__(self, balance: int, wanted: int) -> None:
        super().__init__(f"gift card has {balance} cents, order wants {wanted}")
        self.balance = balance
        self.wanted = wanted


async def reserve(
    db: AsyncSession, gift_card_id: uuid.UUID, order_id: uuid.UUID, amount_cents: int, now: datetime
) -> None:
    """Hold `amount_cents` of the card for an order. Raises NotEnoughBalance if the card can't
    cover it. Doesn't commit: the hold and whatever the caller does with the order are one
    transaction.
    """
    # Lock first, so the balance read below is still true when the entry is written: another
    # order for this card waits here until we commit, and then reads a balance that has our hold
    # in it. Locking after the read would be too late: both would have read the old balance.
    await lock_card(db, gift_card_id)
    balance = await balance_cents(db, gift_card_id)
    if balance < amount_cents:
        raise NotEnoughBalance(balance, amount_cents)
    db.add(_entry(gift_card_id, order_id, "reserve", -amount_cents, now))


def take_back(db: AsyncSession, gift_card_id: uuid.UUID, cents: int, now: datetime) -> None:
    """The entry for money that is gone for its holder without buying anything. Doesn't commit."""
    db.add(GiftCardEntry(gift_card_id=gift_card_id, kind="void", amount_cents=-cents, at=now))


async def held_cents(db: AsyncSession, gift_card_id: uuid.UUID) -> int:
    """What unpaid orders hold of the card: not spent, but not free either."""
    total = await db.scalar(
        select(func.coalesce(func.sum(GiftCardEntry.amount_cents), 0)).where(
            GiftCardEntry.gift_card_id == gift_card_id, GiftCardEntry.kind.in_(_HOLDS)
        )
    )
    return -int(total or 0)


async def held_for_cart(db: AsyncSession, gift_card_id: uuid.UUID, cart_id: uuid.UUID) -> int:
    """What this cart's own orders hold of the card. Checking out again replaces an unpaid order
    and frees its hold, so for that customer this money is still there to use."""
    total = await db.scalar(
        select(func.coalesce(func.sum(GiftCardEntry.amount_cents), 0))
        .join(Order, Order.id == GiftCardEntry.order_id)
        .where(
            GiftCardEntry.gift_card_id == gift_card_id,
            GiftCardEntry.kind.in_(_HOLDS),
            Order.cart_id == cart_id,
        )
    )
    return -int(total or 0)


async def release(db: AsyncSession, order_id: uuid.UUID, now: datetime) -> None:
    """The order won't happen: give back what it held. If the card was voided in the meantime,
    that money is voided as well (ADR-0024). Doesn't commit.

    The caller holds the order's lock, so an order's hold ends once. Nothing left to end is fine:
    most orders use no gift card."""
    for card_id, cents in await _held_by_order(db, order_id):
        db.add(_entry(card_id, order_id, "release", cents, now))
        # Write first, then look: the entry's foreign key check shares the card's row, which
        # waits for a void in progress. Looking first could miss it.
        await db.flush()
        if await db.scalar(select(GiftCard.voided_at).where(GiftCard.id == card_id)):
            take_back(db, card_id, cents, now)


async def spend(db: AsyncSession, order: Order, now: datetime) -> None:
    """The order is paid: what it held is gone for good. The hold ends and the same amount is
    spent in one transaction, so nobody ever sees the money as free in between. Doesn't commit.
    """
    for card_id, cents in await _held_by_order(db, order.id):
        db.add(_entry(card_id, order.id, "release", cents, now))
        db.add(_entry(card_id, order.id, "spend", -cents, now))
        payload = events.GiftCardRedeemed(
            gift_card_id=card_id,
            order_id=order.id,
            user_id_hash=outbox.hashes(db).of(order.user_id),  # who spent it
            amount_cents=cents,
        )
        event = events.GiftCardRedeemedEvent(
            event_id=outbox.new_event_id(), event_time=now, payload=payload
        )
        outbox.record(db, event)


async def _held_by_order(db: AsyncSession, order_id: uuid.UUID) -> list[tuple[uuid.UUID, int]]:
    """Each card the order still holds money on, and how much."""
    rows = await db.execute(
        select(GiftCardEntry.gift_card_id, -func.sum(GiftCardEntry.amount_cents))
        .where(GiftCardEntry.order_id == order_id, GiftCardEntry.kind.in_(_HOLDS))
        .group_by(GiftCardEntry.gift_card_id)
        .having(func.sum(GiftCardEntry.amount_cents) < 0)
    )
    return [(card_id, int(cents)) for card_id, cents in rows]


def _entry(
    card_id: uuid.UUID, order_id: uuid.UUID, kind: str, amount_cents: int, now: datetime
) -> GiftCardEntry:
    return GiftCardEntry(
        gift_card_id=card_id, order_id=order_id, kind=kind, amount_cents=amount_cents, at=now
    )
