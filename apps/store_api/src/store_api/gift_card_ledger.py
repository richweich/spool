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

Nothing here stops two orders from spending the same money: reading a balance and then writing
an entry is only safe while the card's row is locked.
"""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.models import GiftCard, GiftCardEntry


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
