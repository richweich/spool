"""The outbox relay against real Postgres: with a fake publisher for the rules (what is marked,
what is retried, no cursor, two relays), and once end to end against a real Kafka broker."""

import asyncio
import json
import socket
import time
import uuid
from collections.abc import Iterator, Sequence

import pytest
from confluent_kafka import Consumer
from confluent_kafka.admin import AdminClient
from confluent_kafka.cimpl import NewTopic  # where admin gets it; the stubs export it here
from conftest import Sql
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from sqlalchemy import text
from test_store_api_auth import signup
from testcontainers.core.container import DockerContainer

from payguard.common.schemas import STORE_EVENTS_TOPIC, UserSignedUp, parse_store_event
from store_api.db import create_engine, create_sessionmaker
from store_api.relay import (
    KafkaPublisher,
    Outgoing,
    clean_up,
    delete_published,
    measure_backlog,
    relay_batch,
)
from store_api.settings import Settings

pytestmark = pytest.mark.integration

KAFKA_IMAGE = "apache/kafka:4.4.0"  # as infra/compose/compose.yaml (ADR-0001)


def add_row(sql: Sql, key: str = "k" * 64) -> int:
    """An outbox row with a minimal message; the relay doesn't look inside."""
    [(row_id,)] = sql(
        "INSERT INTO outbox_events (event_id, topic, key, value) VALUES"
        " (:event_id, 'store.events', :key, CAST(:value AS jsonb)) RETURNING id",
        {"event_id": uuid.uuid4(), "key": key, "value": json.dumps({"n": 1})},
    )
    return int(row_id)


def unpublished(sql: Sql) -> list[int]:
    return [row_id for (row_id,) in sql(
        "SELECT id FROM outbox_events WHERE published_at IS NULL ORDER BY id"
    )]  # fmt: skip


class FakePublisher:
    """Records what it was given; refuses the ids in `refuse`; can take its time."""

    def __init__(self, refuse: set[int] | None = None, delay: float = 0.0) -> None:
        self.batches: list[list[int]] = []
        self.refuse = refuse or set()
        self.delay = delay

    async def publish(self, messages: Sequence[Outgoing]) -> set[int]:
        self.batches.append([m.id for m in messages])
        await asyncio.sleep(self.delay)
        return {m.id for m in messages} - self.refuse


class BrokenPublisher:
    async def publish(self, messages: Sequence[Outgoing]) -> set[int]:
        raise RuntimeError("Kafka is gone")


def relay(settings: Settings, publisher: object, batch_size: int = 100) -> int:
    async def run() -> int:
        engine = create_engine(settings)
        try:
            return await relay_batch(
                create_sessionmaker(engine, settings),
                publisher,  # type: ignore[arg-type]
                batch_size,
            )
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_rows_go_out_in_id_order_and_only_confirmed_ones_are_marked(
    clean_state: Settings, sql: Sql
) -> None:
    rows = [add_row(sql, key=f"user{n}") for n in range(4)]  # keys of their own: see below
    publisher = FakePublisher(refuse={rows[2]})

    assert relay(clean_state, publisher) == 3
    assert publisher.batches == [rows]
    assert unpublished(sql) == [rows[2]]  # refused: tried again next time

    publisher.refuse = set()
    assert relay(clean_state, publisher) == 1
    assert publisher.batches[-1] == [rows[2]]
    assert unpublished(sql) == []
    assert relay(clean_state, publisher) == 0  # nothing left: nothing sent


def test_after_a_failure_later_rows_with_its_key_go_again_after_it(
    clean_state: Settings, sql: Sql
) -> None:
    """The blocklist's compacted topic keeps a key's last message: it must be the newest."""
    blocked = add_row(sql, "card:x")
    add_row(sql, "card:y")  # another key: marked as usual
    removed = add_row(sql, "card:x")
    publisher = FakePublisher(refuse={blocked})

    assert relay(clean_state, publisher) == 1
    assert unpublished(sql) == [blocked, removed]  # Kafka has `removed`; it goes again anyway

    publisher.refuse = set()
    assert relay(clean_state, publisher) == 2
    assert publisher.batches[-1] == [blocked, removed]  # the key's last message is `removed`
    assert unpublished(sql) == []


def test_a_failed_send_marks_nothing(clean_state: Settings, sql: Sql) -> None:
    rows = [add_row(sql) for _ in range(2)]
    with pytest.raises(RuntimeError):
        relay(clean_state, BrokenPublisher())
    assert unpublished(sql) == rows


def test_batches_are_capped(clean_state: Settings, sql: Sql) -> None:
    rows = [add_row(sql) for _ in range(5)]
    publisher = FakePublisher()
    relay(clean_state, publisher, batch_size=2)
    assert publisher.batches == [rows[:2]]


def test_a_row_that_commits_late_is_not_skipped(clean_state: Settings, sql: Sql) -> None:
    """Why there is no "after the last id sent" cursor: a smaller id can commit later."""

    async def run() -> FakePublisher:
        engine = create_engine(clean_state)
        sessions = create_sessionmaker(engine, clean_state)
        publisher = FakePublisher()
        try:
            async with engine.connect() as slow:  # a checkout still in its transaction
                await slow.execute(
                    text(
                        "INSERT INTO outbox_events (event_id, topic, key, value)"
                        " VALUES (gen_random_uuid(), 'store.events', 'slow', '{}')"
                    )
                )
                async with engine.begin() as fast:  # a bigger id, committed first
                    await fast.execute(
                        text(
                            "INSERT INTO outbox_events (event_id, topic, key, value)"
                            " VALUES (gen_random_uuid(), 'store.events', 'fast', '{}')"
                        )
                    )
                await relay_batch(sessions, publisher, 100)
                await slow.commit()
            await relay_batch(sessions, publisher, 100)
            return publisher
        finally:
            await engine.dispose()

    publisher = asyncio.run(run())
    first, second = publisher.batches
    assert second[0] < first[0]  # the smaller id went out after the bigger one
    assert unpublished(sql) == []


def test_two_relays_never_send_the_same_row_at_once(clean_state: Settings, sql: Sql) -> None:
    rows = [add_row(sql) for _ in range(6)]

    async def run() -> list[FakePublisher]:
        engine = create_engine(clean_state)
        sessions = create_sessionmaker(engine, clean_state)
        publishers = [FakePublisher(delay=0.3), FakePublisher(delay=0.3)]
        try:
            await asyncio.gather(*(relay_batch(sessions, p, 3) for p in publishers))
            return publishers
        finally:
            await engine.dispose()

    a, b = asyncio.run(run())
    assert sorted(a.batches[0] + b.batches[0]) == rows  # each row once: SKIP LOCKED
    assert unpublished(sql) == []


def remaining(sql: Sql) -> list[int]:
    return [row_id for (row_id,) in sql("SELECT id FROM outbox_events ORDER BY id")]


def age(sql: Sql, row_id: int, published_days_ago: float | None, created_days_ago: float) -> None:
    sql(
        "UPDATE outbox_events SET created_at = now() - make_interval(days => :created),"
        " published_at = now() - make_interval(days => :published) WHERE id = :id",
        {"created": created_days_ago, "published": published_days_ago, "id": row_id},
    )


def delete_old(settings: Settings, batch_size: int = 100) -> int:
    async def run() -> int:
        engine = create_engine(settings)
        try:
            return await delete_published(create_sessionmaker(engine, settings), 7, batch_size)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_only_rows_published_past_retention_are_deleted(clean_state: Settings, sql: Sql) -> None:
    gone, recent, stuck, fresh = (add_row(sql) for _ in range(4))
    age(sql, gone, published_days_ago=8, created_days_ago=8)
    age(sql, recent, published_days_ago=6, created_days_ago=9)  # published late: 6 days is young
    age(sql, stuck, published_days_ago=None, created_days_ago=30)  # never sent: kept, however old
    assert delete_old(clean_state) == 1
    assert remaining(sql) == [recent, stuck, fresh]


def test_cleanup_goes_a_batch_at_a_time_until_done(clean_state: Settings, sql: Sql) -> None:
    rows = [add_row(sql) for _ in range(5)]
    keep = add_row(sql)
    for row_id in rows:
        age(sql, row_id, published_days_ago=10, created_days_ago=10)
    assert delete_old(clean_state, batch_size=2) == 2
    assert remaining(sql) == [*rows[2:], keep]  # oldest ids first

    async def run() -> None:
        engine = create_engine(clean_state)
        try:
            settings = clean_state.model_copy(update={"relay_batch_size": 2})
            await clean_up(create_sessionmaker(engine, settings), settings)
        finally:
            await engine.dispose()

    asyncio.run(run())
    assert remaining(sql) == [keep]
    assert REGISTRY.get_sample_value("store_relay_deleted_total") is not None


def test_the_backlog_is_measured(clean_state: Settings, sql: Sql) -> None:
    add_row(sql)
    sql("UPDATE outbox_events SET created_at = now() - interval '90 seconds'")

    async def run() -> None:
        engine = create_engine(clean_state)
        try:
            await measure_backlog(create_sessionmaker(engine, clean_state))
        finally:
            await engine.dispose()

    asyncio.run(run())
    assert REGISTRY.get_sample_value("store_outbox_unpublished") == 1
    oldest = REGISTRY.get_sample_value("store_outbox_oldest_unpublished_seconds")
    assert oldest is not None and 90 <= oldest < 120


# --- end to end, with a real broker ---------------------------------------------------------


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


@pytest.fixture(scope="module")
def kafka(postgres: object) -> Iterator[str]:
    """One KRaft broker from the official image; its bootstrap address. The host port is picked
    first and used inside too, since Kafka tells clients which address to come back to."""
    port = free_port()
    broker = (
        DockerContainer(KAFKA_IMAGE)
        .with_bind_ports(port, port)
        .with_env("CLUSTER_ID", "c3Bvb2wtcmVsYXktdGVzdA")
        .with_env("KAFKA_NODE_ID", "1")
        .with_env("KAFKA_PROCESS_ROLES", "broker,controller")
        .with_env("KAFKA_LISTENERS", f"PLAINTEXT://:{port},CONTROLLER://:9093")
        .with_env("KAFKA_ADVERTISED_LISTENERS", f"PLAINTEXT://127.0.0.1:{port}")
        .with_env(
            "KAFKA_LISTENER_SECURITY_PROTOCOL_MAP", "CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT"
        )
        .with_env("KAFKA_CONTROLLER_LISTENER_NAMES", "CONTROLLER")
        .with_env("KAFKA_CONTROLLER_QUORUM_VOTERS", "1@localhost:9093")
        .with_env("KAFKA_AUTO_CREATE_TOPICS_ENABLE", "false")
        .with_env("KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR", "1")
        .with_env("KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR", "1")
        .with_env("KAFKA_TRANSACTION_STATE_LOG_MIN_ISR", "1")
        .with_env("KAFKA_SHARE_COORDINATOR_STATE_TOPIC_REPLICATION_FACTOR", "1")
        .with_env("KAFKA_SHARE_COORDINATOR_STATE_TOPIC_MIN_ISR", "1")
        .with_env("KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS", "0")
        .with_env("KAFKA_HEAP_OPTS", "-Xms256m -Xmx512m")
    )
    with broker:
        bootstrap = f"127.0.0.1:{port}"
        admin = AdminClient({"bootstrap.servers": bootstrap})
        deadline = time.monotonic() + 60
        while True:  # the JVM takes a few seconds
            try:
                admin.list_topics(timeout=2)
                break
            except Exception:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)
        # As infra/compose/kafka/create-topics.sh.
        topic = NewTopic(
            STORE_EVENTS_TOPIC,
            num_partitions=3,
            replication_factor=1,
            config={"message.timestamp.type": "LogAppendTime"},
        )
        admin.create_topics([topic])[STORE_EVENTS_TOPIC].result(timeout=30)
        yield bootstrap


def test_a_signup_reaches_kafka_keyed_by_its_user(
    kafka: str, client: TestClient, sql: Sql, clean_state: Settings
) -> None:
    signup(client)
    settings = clean_state.model_copy(update={"kafka_bootstrap_servers": kafka})
    publisher = KafkaPublisher(settings)
    try:
        assert relay(settings, publisher) == 1
    finally:
        publisher.close()
    assert unpublished(sql) == []

    consumer = Consumer(
        {
            "bootstrap.servers": kafka,
            "group.id": f"test-{uuid.uuid4()}",
            "auto.offset.reset": "earliest",
        }
    )
    try:
        consumer.subscribe([STORE_EVENTS_TOPIC])
        deadline = time.monotonic() + 30
        message = None
        while message is None and time.monotonic() < deadline:
            message = consumer.poll(1)
    finally:
        consumer.close()
    assert message is not None and message.error() is None
    event = parse_store_event(message.value() or b"")
    assert isinstance(event, UserSignedUp)
    assert message.key() == (event.payload.user_id_hash or "").encode()
    [(event_id,)] = sql("SELECT event_id FROM outbox_events")
    assert event.event_id == event_id
