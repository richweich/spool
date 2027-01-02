"""The fulfillment simulator: moves paid shipments along, on the clock (S3). There is no
warehouse, carrier or florist behind the store, so the worker plays all three.

A shipment is due at `next_move_at`. Paying its order sets it (`release`, in the same
transaction, so a paid order can't be forgotten); each move sets the next one; none is left once
it is delivered. The worker takes one due shipment at a time (`FOR UPDATE SKIP LOCKED`, like
events and emails) and `shipments.check_shipment_move` has the last word on every move.

- **Parcel:** packed for a day, then in transit for the country's `transit_days`.
- **Flowers:** wait for their delivery date; out at 08:00 UTC, delivered at 12:00 UTC. At those
  hours it is the chosen date everywhere we ship (UTC-8 to UTC+11). Paid too late for that, they
  go out as soon as they can.

**A move is stamped with the time it was due, not the time the worker got to it** (ADR-0020), and
the next one counts from there. So the history doesn't depend on how often the worker polls or
whether it was down for a day, and the simulator (S7) gets the same dates at any replay speed.
"""

import uuid
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from payguard.common import schemas as events
from store_api import outbox
from store_api.clock import Clock
from store_api.models import Order, Shipment
from store_api.shipments import ALLOWED, check_shipment_move
from store_api.shipping import country

PACKING = timedelta(days=1)
FLOWERS_OUT = time(8, tzinfo=UTC)
FLOWERS_ON_THE_ROAD = timedelta(hours=4)

_CANCELABLE = [status for status, targets in ALLOWED.items() if "canceled" in targets]
_HOLDABLE = [status for status, targets in ALLOWED.items() if "on_hold" in targets]
_RELEASABLE = ["pending", *(status for status, targets in ALLOWED.items() if "pending" in targets)]


async def release(db: AsyncSession, order: Order, now: datetime) -> None:
    """The order is paid: its shipments are due for work, those held for review too (back to
    pending, where the worker picks them up). Doesn't commit."""
    released = await db.scalars(
        update(Shipment)
        .where(Shipment.order_id == order.id, Shipment.status.in_(_RELEASABLE))
        .values(status="pending", next_move_at=now)
        .returning(Shipment)
    )
    for shipment in released:
        _record(db, events.ShipmentReleased, shipment, order.user_id, now)


async def hold(db: AsyncSession, order: Order) -> None:
    """The order is in review: its shipments wait, not due for any work. Doesn't commit. No
    event: nothing was released, and `payment.authorized` (capture manual) already says the
    order is held."""
    await db.execute(
        update(Shipment)
        .where(Shipment.order_id == order.id, Shipment.status.in_(_HOLDABLE))
        .values(status="on_hold", next_move_at=None)
    )


async def cancel(db: AsyncSession, order: Order, now: datetime) -> None:
    """The order won't happen: cancel its shipments that haven't left. Doesn't commit."""
    canceled = await db.scalars(
        update(Shipment)
        .where(Shipment.order_id == order.id, Shipment.status.in_(_CANCELABLE))
        .values(status="canceled", next_move_at=None)
        .returning(Shipment)
    )
    for shipment in canceled:
        _record(db, events.ShipmentCanceled, shipment, order.user_id, now)


_ShipmentEvent = (
    type[events.ShipmentReleased]
    | type[events.ShipmentShipped]
    | type[events.ShipmentDelivered]
    | type[events.ShipmentCanceled]
)


def _record(
    db: AsyncSession, event: _ShipmentEvent, shipment: Shipment, user_id: uuid.UUID, at: datetime
) -> None:
    payload = events.ShipmentMoved.model_validate(  # validated, as kind is a str column
        {
            "shipment_id": shipment.id,
            "order_id": shipment.order_id,
            "user_id_hash": outbox.hashes(db).of(user_id),
            "kind": shipment.kind,
        }
    )
    outbox.record(db, event(event_id=outbox.new_event_id(), event_time=at, payload=payload))


async def move_next_shipment(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock
) -> Shipment | None:
    """Make the next due move, if any, and return the shipment as it is after it."""
    async with sessionmaker() as db:
        shipment = await db.scalar(
            select(Shipment)
            .where(Shipment.next_move_at <= clock.now())
            .order_by(Shipment.next_move_at, Shipment.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if shipment is None or shipment.next_move_at is None:
            return None
        due = shipment.next_move_at
        _move(shipment, due)
        moved: dict[str, _ShipmentEvent] = {
            "shipped": events.ShipmentShipped,
            "delivered": events.ShipmentDelivered,
        }
        if shipment.status in moved:  # into processing is internal: released said it's coming
            owner = select(Order.user_id).where(Order.id == shipment.order_id)
            user_id = (await db.execute(owner)).scalar_one()
            _record(db, moved[shipment.status], shipment, user_id, due)  # due time, ADR-0020
        await db.commit()
        return shipment


def _move(shipment: Shipment, due: datetime) -> None:
    """One step forward, as of `due`, and when the next one is."""
    next_move_at: datetime | None
    match shipment.status:
        case "pending":
            to, next_move_at = "processing", _leaves_at(shipment, due)
        case "processing":
            to, next_move_at = "shipped", due + _time_on_the_road(shipment)
            shipment.shipped_at = due
        case _:  # "shipped": the database lets no other status be due
            to, next_move_at = "delivered", None
            shipment.delivered_at = due
    check_shipment_move(shipment.status, to)
    shipment.status = to
    shipment.next_move_at = next_move_at


def _leaves_at(shipment: Shipment, due: datetime) -> datetime:
    if shipment.delivery_date is None:
        return due + PACKING
    return max(due, datetime.combine(shipment.delivery_date, FLOWERS_OUT))


def _time_on_the_road(shipment: Shipment) -> timedelta:
    if shipment.kind == "flowers":
        return FLOWERS_ON_THE_ROAD
    return timedelta(days=country(shipment.country).transit_days)
