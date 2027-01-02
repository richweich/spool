"""The blocklist's source of truth (S6, ADR-0031): what a reviewer blocked when rejecting an order,
kept in Postgres and sent to PayGuard as `blocklist.changed` events on `store.blocklist`.

- **Who adds.** Only a person, by rejecting a review and ticking what to block (the reject form
  ticks the card and the account; a device or an address is often shared by a household, so a
  reviewer ticks those on purpose). The store's reject at the deadline blocks nothing: nobody
  judged the order (ADR-0029).
- **The same values PayGuard checks.** Each kind is the keyed hash `/decide` gets for it
  (`risk.build_request`): the account's and the device's IDs hashed, the card's stored
  fingerprint hash, the shipment's address hash. The device is the one the order was placed
  from.
- **Once.** Blocking something already blocked adds nothing; removing an entry keeps its row,
  and blocking it again later makes a new one. Every add and removal writes its `audit_log`
  row and its event in the same transaction.
"""

import uuid
from datetime import datetime
from typing import cast, get_args

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from payguard.common import schemas as events
from payguard.common.schemas import BlockKind
from store_api import outbox
from store_api.models import (
    AuditLogEntry,
    BlocklistEntry,
    Device,
    Order,
    Payment,
    Shipment,
    User,
)
from store_api.risk import user_agent_family

KINDS: tuple[BlockKind, ...] = get_args(BlockKind)  # the order a reviewer reads them in


class NotBlockable(Exception):
    """The order has nothing of this kind to block: no card (gift cards paid), no address."""

    def __init__(self, kinds: list[BlockKind]) -> None:
        super().__init__(", ".join(kinds))
        self.kinds = kinds


class NoSuchEntry(Exception):
    pass


class AlreadyRemoved(Exception):
    pass


class BlockedCard(BaseModel):
    brand: str
    country: str | None
    funding: str | None


class BlockedEntry(BaseModel):
    id: uuid.UUID
    kind: BlockKind
    value_hash: str  # a keyed hash, nothing personal: what PayGuard matches on
    order_id: uuid.UUID  # the rejected order it came from
    customer_email: str  # whose order that was
    added_by: str  # the reviewer's email
    added_at: datetime
    note: str  # the reviewer's, from the audit log
    # What the hash stands for, so a person can tell entries apart. Only the one for its kind.
    card: BlockedCard | None = None
    place: str | None = None  # "Berlin, DE"
    browser: str | None = None  # "Chrome"


async def blockable(db: AsyncSession, order: Order) -> dict[BlockKind, list[str]]:
    """What a reject of this order could block, as the hashes PayGuard gets. Every order has an
    account and a device; a card and an address only if it had one."""
    hashes = outbox.hashes(db)
    found: dict[BlockKind, list[str]] = {
        "user": [hashes.of(order.user_id)],
        "device": [hashes.of(order.device_id)],
    }
    card = await db.scalar(
        select(Payment.card_fingerprint_hash)
        .where(Payment.order_id == order.id, Payment.card_fingerprint_hash.is_not(None))
        .order_by(Payment.created_at.desc(), Payment.id)
        .limit(1)
    )
    if card is not None:
        found["card"] = [card]
    addresses = sorted(
        set(
            await db.scalars(
                select(Shipment.address_hash).where(
                    Shipment.order_id == order.id, Shipment.address_hash.is_not(None)
                )
            )
        )
    )
    if addresses:
        found["address"] = [a for a in addresses if a is not None]
    return {kind: found[kind] for kind in KINDS if kind in found}


async def check_blockable(db: AsyncSession, order: Order, kinds: list[BlockKind]) -> None:
    """Raise NotBlockable before anything changes if a kind asked for isn't there."""
    found = await blockable(db, order)
    missing = [kind for kind in kinds if kind not in found]
    if missing:
        raise NotBlockable(missing)


async def block(
    db: AsyncSession,
    order: Order,
    kinds: list[BlockKind],
    admin_id: uuid.UUID,
    note: str,
    now: datetime,
) -> list[BlockKind]:
    """Block what the reviewer ticked; returns the kinds now blocked (some may have been already).
    Doesn't commit."""
    found = await blockable(db, order)
    wanted = [kind for kind in KINDS if kind in kinds]
    missing = [kind for kind in wanted if kind not in found]
    if missing:
        raise NotBlockable(missing)
    for kind in wanted:
        for value_hash in found[kind]:
            entry_id = await db.scalar(
                insert(BlocklistEntry)
                .values(
                    kind=kind,
                    value_hash=value_hash,
                    order_id=order.id,
                    added_by=admin_id,
                    added_at=now,
                )
                .on_conflict_do_nothing(
                    index_elements=["kind", "value_hash"],
                    index_where=text("removed_at IS NULL"),
                )
                .returning(BlocklistEntry.id)
            )
            if entry_id is None:  # blocked already, by an earlier reject: that entry stands
                continue
            db.add(
                AuditLogEntry(
                    at=now, actor_id=admin_id, action="blocklist.add", target_id=entry_id, note=note
                )
            )
            _changed(db, entry_id, kind, value_hash, order.id, blocked=True, now=now)
    return wanted


async def remove(
    db: AsyncSession, entry_id: uuid.UUID, admin_id: uuid.UUID, note: str, now: datetime
) -> None:
    """Take an entry off the blocklist; PayGuard lets it through again once its copy has the
    event. Doesn't commit."""
    entry = await db.scalar(
        select(BlocklistEntry).where(BlocklistEntry.id == entry_id).with_for_update()
    )
    if entry is None:
        raise NoSuchEntry(entry_id)
    if entry.removed_at is not None:
        raise AlreadyRemoved(entry_id)
    entry.removed_at = now
    entry.removed_by = admin_id
    db.add(
        AuditLogEntry(
            at=now, actor_id=admin_id, action="blocklist.remove", target_id=entry.id, note=note
        )
    )
    _changed(
        db,
        entry.id,
        cast(BlockKind, entry.kind),
        entry.value_hash,
        entry.order_id,
        blocked=False,
        now=now,
    )


def _changed(
    db: AsyncSession,
    entry_id: uuid.UUID,
    kind: BlockKind,
    value_hash: str,
    order_id: uuid.UUID,
    *,
    blocked: bool,
    now: datetime,
) -> None:
    outbox.record_blocklist(
        db,
        events.BlocklistChangedEvent(
            event_id=outbox.new_event_id(),
            event_time=now,
            payload=events.BlocklistChanged(
                entry_id=entry_id,
                kind=kind,
                value_hash=value_hash,
                blocked=blocked,
                order_id=order_id,
            ),
        ),
    )


async def active(db: AsyncSession) -> list[BlockedEntry]:
    """Everything blocked now, the newest first (one reject's entries in the order the form lists
    them), with what each hash stands for. All of it: a few per rejected order."""
    reviewer, customer = aliased(User), aliased(User)
    found = (
        await db.execute(
            select(BlocklistEntry, Order, reviewer.email, customer.email)
            .join(Order, Order.id == BlocklistEntry.order_id)
            .join(reviewer, reviewer.id == BlocklistEntry.added_by)
            .join(customer, customer.id == Order.user_id)
            .where(BlocklistEntry.removed_at.is_(None))
        )
    ).all()
    rows = sorted(found, key=lambda row: (-row[0].added_at.timestamp(), _rank(row[0])))
    added = await db.execute(
        select(AuditLogEntry.target_id, AuditLogEntry.note).where(
            AuditLogEntry.action == "blocklist.add",
            AuditLogEntry.target_id.in_([entry.id for entry, *_ in rows]),
        )
    )
    notes = {target_id: note for target_id, note in added}
    shown = []
    for entry, order, added_by, customer_email in rows:
        card, place, browser = await _what(db, entry, order)
        shown.append(
            BlockedEntry(
                id=entry.id,
                kind=cast(BlockKind, entry.kind),
                value_hash=entry.value_hash,
                order_id=order.id,
                customer_email=customer_email,
                added_by=added_by,
                added_at=entry.added_at,
                note=notes.get(entry.id, ""),
                card=card,
                place=place,
                browser=browser,
            )
        )
    return shown


async def _what(
    db: AsyncSession, entry: BlocklistEntry, order: Order
) -> tuple[BlockedCard | None, str | None, str | None]:
    """The card, the place and the browser an entry stands for; only its own kind's is set."""
    if entry.kind == "card":
        payment = await db.scalar(
            select(Payment)
            .where(Payment.order_id == order.id, Payment.card_fingerprint_hash == entry.value_hash)
            .limit(1)
        )
        card = (
            None
            if payment is None
            else BlockedCard(
                brand=payment.card_brand, country=payment.card_country, funding=payment.card_funding
            )
        )
        return card, None, None
    if entry.kind == "address":
        shipment = await db.scalar(
            select(Shipment)
            .where(Shipment.order_id == order.id, Shipment.address_hash == entry.value_hash)
            .limit(1)
        )
        return None, None if shipment is None else f"{shipment.city}, {shipment.country}", None
    if entry.kind == "device":
        agent = await db.scalar(select(Device.user_agent).where(Device.id == order.device_id))
        return None, None, user_agent_family(agent)
    return None, None, None


async def of_order(db: AsyncSession, order_id: uuid.UUID) -> list[BlocklistEntry]:
    """What rejecting this order blocked, removed entries included."""
    found = await db.scalars(select(BlocklistEntry).where(BlocklistEntry.order_id == order_id))
    return sorted(found, key=lambda entry: (entry.added_at, _rank(entry)))


def _rank(entry: BlocklistEntry) -> int:
    return KINDS.index(cast(BlockKind, entry.kind))
