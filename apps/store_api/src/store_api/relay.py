"""The outbox relay: publishes `outbox_events` to Kafka (S5, ADR-0026). Its own process,
`store-relay`, so Kafka being down never stalls checkouts, emails or webhooks: events just wait
in Postgres and go out when Kafka is back.

One batch: lock up to `relay_batch_size` unpublished rows in id order (`FOR UPDATE SKIP LOCKED`),
send them, wait until Kafka has confirmed each one, then set `published_at` on the confirmed
ones and commit. A row is marked only after Kafka has it, never before, so nothing is lost.
The price is duplicates: if the relay dies between Kafka's confirmation and the commit, those
rows are sent again. That is at-least-once delivery, and consumers deduplicate on `event_id`.

- **No cursor.** Rows are picked by `published_at IS NULL`, not "after the last id sent". Ids are
  handed out when a row is inserted, not when its transaction commits, so a row with a smaller id
  can appear after a bigger one was sent; a cursor would skip it forever.
- **One relay at a time is the plan.** SKIP LOCKED makes a second one safe (no row sent by both
  in one go), but two relays can interleave one user's events; one keeps them in order.
- **After a delivery failure, the last message per key is still the newest.** A failed row is
  retried after later ones went out. So a later row with the same topic and key, confirmed in
  the same batch, isn't marked either: it goes again after the failed one. Kafka gets a
  duplicate, and a key's last message is its latest event, which the compacted blocklist topic
  relies on (ADR-0031). A consumer that drops duplicates by `event_id` can still see that key's
  events out of order: consumers use `event_time` for anything about time, never arrival order.

Every few minutes the relay also deletes published rows older than the topic's retention, so
the table holds about a week of events however long the store runs. Unpublished rows are never
deleted, however old.
"""

import asyncio
import contextlib
import json
import signal
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Protocol

import structlog
from confluent_kafka import KafkaError, Message, Producer
from prometheus_client import Counter, Gauge, start_http_server
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from payguard.common.logging import configure_logging
from store_api.db import create_engine, create_sessionmaker
from store_api.models import OutboxEvent
from store_api.settings import Settings

log = structlog.get_logger(__name__)

PUBLISHED = Counter("store_relay_published_total", "Outbox events Kafka confirmed.")
FAILED = Counter("store_relay_failed_total", "Outbox events Kafka refused or timed out on.")
DELETED = Counter("store_relay_deleted_total", "Published outbox rows deleted after retention.")
UNPUBLISHED = Gauge("store_outbox_unpublished", "Outbox events waiting for the relay.")
OLDEST = Gauge(
    "store_outbox_oldest_unpublished_seconds",
    "Age of the oldest event waiting for the relay (0 when none): how far behind Kafka is.",
)


@dataclass(frozen=True)
class Outgoing:
    id: int  # the outbox row
    topic: str
    key: bytes
    value: bytes


class Publisher(Protocol):
    async def publish(self, messages: Sequence[Outgoing]) -> set[int]:
        """Send the messages; the ids of those Kafka confirmed."""
        ...


class KafkaPublisher:
    """A librdkafka producer. Idempotent: its own retries neither duplicate nor reorder messages
    within a partition (it can't help when the relay itself restarts: that's what event_id is
    for). acks=all: confirmed means every in-sync replica has it."""

    def __init__(self, settings: Settings) -> None:
        if not settings.kafka_bootstrap_servers:
            raise ValueError("kafka_bootstrap_servers is required for the relay")
        self._timeout = settings.relay_delivery_timeout_seconds
        self._producer = Producer(
            {
                "bootstrap.servers": settings.kafka_bootstrap_servers,
                "client.id": "store-relay",
                "enable.idempotence": True,
                "acks": "all",
                # A message not confirmed by then fails, and its row waits for the next batch.
                "message.timeout.ms": int(self._timeout * 1000),
                "linger.ms": 5,  # a batch goes out as a few requests, not one per message
            }
        )

    async def publish(self, messages: Sequence[Outgoing]) -> set[int]:
        delivered: set[int] = set()

        def on_delivery(row_id: int) -> Callable[[KafkaError | None, Message], None]:
            def done(error: KafkaError | None, _message: Message) -> None:
                if error is None:
                    delivered.add(row_id)
                else:
                    log.warning("relay_delivery_failed", outbox_id=row_id, error=error.str())

            return done

        for message in messages:
            self._producer.produce(
                message.topic, message.value, message.key, on_delivery=on_delivery(message.id)
            )
        # flush waits for every confirmation or failure and runs the callbacks. It blocks, so it
        # runs in a thread. message.timeout.ms bounds it; the margin covers the last callbacks.
        left = await asyncio.to_thread(self._producer.flush, self._timeout + 5)
        if left:  # not expected: drop what is still queued, its rows stay unpublished
            self._producer.purge()
            await asyncio.to_thread(self._producer.flush, 1)
        return delivered

    def close(self) -> None:
        self._producer.flush(self._timeout)


async def relay_batch(
    sessionmaker: async_sessionmaker[AsyncSession], publisher: Publisher, batch_size: int
) -> int:
    """Publish one batch of unpublished events; how many Kafka confirmed. The rows stay locked
    until the commit, at most the delivery timeout: a second relay skips them meanwhile."""
    async with sessionmaker() as db:
        rows = (
            await db.execute(
                select(OutboxEvent.id, OutboxEvent.topic, OutboxEvent.key, OutboxEvent.value)
                .where(OutboxEvent.published_at.is_(None))
                .order_by(OutboxEvent.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        ).all()
        if not rows:
            return 0
        messages = [
            Outgoing(row_id, topic, key.encode(), json.dumps(value).encode())
            for row_id, topic, key, value in rows
        ]
        delivered = await publisher.publish(messages)
        done = markable(messages, delivered)
        if done:
            await db.execute(
                update(OutboxEvent)
                .where(OutboxEvent.id.in_(done))
                .values(published_at=func.now())  # operations time, like created_at
            )
        await db.commit()
    PUBLISHED.inc(len(done))
    FAILED.inc(len(rows) - len(delivered))
    log.info(
        "relay_batch", sent=len(rows), confirmed=len(delivered), held_back=len(delivered - done)
    )
    return len(done)


def markable(messages: Sequence[Outgoing], delivered: set[int]) -> set[int]:
    """The confirmed rows to mark published: not those after a failed row with the same topic and
    key. They go again next batch, after it, so a key's last message stays its newest."""
    failed: set[tuple[str, bytes]] = set()
    done: set[int] = set()
    for message in messages:  # in id order
        key = (message.topic, message.key)
        if message.id not in delivered:
            failed.add(key)
        elif key not in failed:
            done.add(message.id)
    return done


async def measure_backlog(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """How much waits, and for how long: the numbers to alert on when Kafka is away."""
    async with sessionmaker() as db:
        waiting, oldest = (
            await db.execute(
                select(
                    func.count(),
                    func.coalesce(
                        func.extract("epoch", func.now() - func.min(OutboxEvent.created_at)), 0
                    ),
                ).where(OutboxEvent.published_at.is_(None))
            )
        ).one()
    UNPUBLISHED.set(waiting)
    OLDEST.set(float(oldest))


async def delete_published(
    sessionmaker: async_sessionmaker[AsyncSession], retention_days: float, batch_size: int
) -> int:
    """Delete up to `batch_size` rows published more than `retention_days` ago; how many.

    Operations time (`published_at` is Postgres's clock, like `created_at`), not event time:
    this is about how long the copy is useful, not about the data. Oldest ids first, walking
    the primary key: rows are published roughly in id order, so the old ones are at the start
    and no index on `published_at` is needed. Small batches keep each transaction short."""
    cutoff = func.now() - timedelta(days=retention_days)
    old = (
        select(OutboxEvent.id)
        .where(OutboxEvent.published_at < cutoff)
        .order_by(OutboxEvent.id)
        .limit(batch_size)
        .scalar_subquery()
    )
    async with sessionmaker() as db:
        result = await db.execute(delete(OutboxEvent).where(OutboxEvent.id.in_(old)))
        await db.commit()
    deleted: int = result.rowcount  # type: ignore[attr-defined]
    DELETED.inc(deleted)
    return deleted


async def clean_up(sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    """Delete everything past retention, a batch at a time."""
    total = 0
    while True:
        deleted = await delete_published(
            sessionmaker, settings.outbox_retention_days, settings.relay_batch_size
        )
        total += deleted
        if deleted < settings.relay_batch_size:
            break
    if total:
        log.info("outbox_cleaned", deleted=total)


async def run(settings: Settings, publisher: Publisher, stop: asyncio.Event) -> None:
    engine = create_engine(settings)
    sessionmaker = create_sessionmaker(engine, settings)
    log.info("relay_started")
    next_cleanup = 0.0  # monotonic: the first cleanup runs right away
    try:
        while not stop.is_set():
            try:
                confirmed = await relay_batch(sessionmaker, publisher, settings.relay_batch_size)
                await measure_backlog(sessionmaker)
                if time.monotonic() >= next_cleanup:
                    await clean_up(sessionmaker, settings)
                    next_cleanup = time.monotonic() + settings.relay_cleanup_interval_seconds
            except Exception:
                # Postgres down, for example: keep the process up and try again shortly.
                log.exception("relay_iteration_failed")
                confirmed = 0
            if confirmed < settings.relay_batch_size:  # caught up, or Kafka is away: nap
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=settings.relay_poll_seconds)
    finally:
        await engine.dispose()
        log.info("relay_stopped")


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]  # required fields come from the environment
    configure_logging(settings.log_level)
    start_http_server(settings.relay_metrics_port)  # /metrics; the health check reads it too
    publisher = KafkaPublisher(settings)

    async def _main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)  # finish the current batch, then exit
        await run(settings, publisher, stop)

    try:
        asyncio.run(_main())
    finally:
        publisher.close()
