"""The transactional outbox: how store events reach Kafka (STOREFRONT.md section 9, S5).

A request never talks to Kafka. It adds its event to `outbox_events` in the same transaction as
the change it describes, with `record`, and the relay publishes it later. So an event exists
exactly when its change committed (no dual write), and a Kafka outage doesn't fail a checkout.

Identifiers leave the store only as keyed hashes (`Hashes`, from `hashes(db)`), with the same key
as the other identifier hashes (`identifier_hmac_key`), so events, risk requests and the store's
own hashed columns join on the same values.
"""

import json
import uuid
from dataclasses import dataclass

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common.schemas import (
    BLOCKLIST_TOPIC,
    STORE_EVENTS_TOPIC,
    Actor,
    BlocklistChangedEvent,
    StoreEvent,
    blocklist_key,
    partition_key,
    serialize_store_event,
)
from store_api.devices import device_id
from store_api.hashing import keyed_hash
from store_api.models import OutboxEvent
from store_api.net import stored_client_ip
from store_api.settings import Settings


def record(db: AsyncSession, event: StoreEvent) -> None:
    """Add the event to the caller's transaction. Doesn't commit: it commits or rolls back with
    the change it describes."""
    db.add(
        OutboxEvent(
            event_id=event.event_id,
            topic=STORE_EVENTS_TOPIC,
            key=partition_key(event),
            value=json.loads(serialize_store_event(event)),
        )
    )


def record_blocklist(db: AsyncSession, event: BlocklistChangedEvent) -> None:
    """Like `record`, for the blocklist's own compacted topic (ADR-0031)."""
    db.add(
        OutboxEvent(
            event_id=event.event_id,
            topic=BLOCKLIST_TOPIC,
            key=blocklist_key(event),
            value=json.loads(event.model_dump_json()),
        )
    )


HASHES_KEY = "event_hashes"


def hashes(db: AsyncSession) -> "Hashes":
    """The identifier hashes for this session's events (db.create_sessionmaker puts them there)."""
    found = db.info.get(HASHES_KEY)
    if not isinstance(found, Hashes):
        raise RuntimeError("session made without db.create_sessionmaker: no key to hash with")
    return found


def new_event_id() -> uuid.UUID:
    return uuid.uuid4()


@dataclass(frozen=True)
class Hashes:
    """Keyed hashes of the identifiers that appear in events."""

    key: str

    @classmethod
    def from_settings(cls, settings: Settings) -> "Hashes":
        return cls(settings.identifier_hmac_key.get_secret_value())

    def of(self, value: uuid.UUID | str) -> str:
        return keyed_hash(self.key, str(value))

    def maybe(self, value: uuid.UUID | str | None) -> str | None:
        return None if value is None else self.of(value)

    def actor(self, request: Request, settings: Settings) -> Actor:
        """The device and IP behind a customer's request."""
        ip = stored_client_ip(request, settings.trusted_proxy_hops)
        return Actor(device_id_hash=self.of(device_id(request)), ip_hash=self.maybe(ip))
