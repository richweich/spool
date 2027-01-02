"""PayGuard's blocklist copy (ADR-0031) against a real Kafka broker and a real Redis: it reads
the whole compacted topic, keeps its position next to the sets, rebuilds when Redis comes back
empty, and moves bad messages to the dead-letter topic."""

import socket
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
import redis
from confluent_kafka import Consumer, Producer
from confluent_kafka.admin import AdminClient
from confluent_kafka.cimpl import NewTopic  # where admin gets it; the stubs export it here
from testcontainers.community.redis import RedisContainer
from testcontainers.core.container import DockerContainer

from payguard.common.schemas import (
    BLOCKLIST_TOPIC,
    BlocklistChanged,
    BlocklistChangedEvent,
    blocklist_key,
)
from payguard.serving import blocklist_sync, history
from payguard.serving.blocklist_sync import DEAD_LETTER_TOPIC, BlocklistSync
from payguard.serving.settings import Settings

pytestmark = pytest.mark.integration

KAFKA_IMAGE = "apache/kafka:4.4.0"  # as infra/compose/compose.yaml (ADR-0001)
REDIS_IMAGE = "redis:8.12.0-trixie"
CARD, USER = "c" * 64, "d" * 64


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


@pytest.fixture(scope="module")
def kafka() -> Iterator[str]:
    """One KRaft broker, as in the store's relay test; its bootstrap address."""
    port = free_port()
    broker = (
        DockerContainer(KAFKA_IMAGE)
        .with_bind_ports(port, port)
        .with_env("CLUSTER_ID", "cGF5Z3VhcmQtYmxvY2tsaXN0")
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
        yield bootstrap


@pytest.fixture
def topic(kafka: str) -> Iterator[None]:
    """A fresh store.blocklist and its DLQ for each test, as in create-topics.sh."""
    admin = AdminClient({"bootstrap.servers": kafka})
    topics = [
        NewTopic(BLOCKLIST_TOPIC, num_partitions=1, replication_factor=1,
                 config={"cleanup.policy": "compact"}),
        NewTopic(DEAD_LETTER_TOPIC, num_partitions=1, replication_factor=1),
    ]  # fmt: skip
    for future in admin.create_topics(topics).values():
        future.result(timeout=30)
    yield
    for future in admin.delete_topics([BLOCKLIST_TOPIC, DEAD_LETTER_TOPIC]).values():
        future.result(timeout=30)
    while BLOCKLIST_TOPIC in admin.list_topics(timeout=5).topics:  # deletion is asynchronous
        time.sleep(0.2)


@pytest.fixture(scope="module")
def redis_url() -> Iterator[str]:
    with RedisContainer(REDIS_IMAGE) as container:
        host, port = container.get_container_host_ip(), container.get_exposed_port(6379)
        yield f"redis://{host}:{port}/1"


@pytest.fixture
def store(redis_url: str) -> redis.Redis:
    client = redis.Redis.from_url(redis_url)
    client.flushdb()
    return client


def change(kind: str, value_hash: str, blocked: bool) -> BlocklistChangedEvent:
    return BlocklistChangedEvent(
        event_id=uuid.uuid4(),
        event_time=datetime(2027, 1, 2, 10, tzinfo=UTC),
        payload=BlocklistChanged(
            entry_id=uuid.uuid4(),
            kind=kind,  # type: ignore[arg-type]
            value_hash=value_hash,
            blocked=blocked,
            order_id=uuid.uuid4(),
        ),
    )


def publish(kafka: str, *events: BlocklistChangedEvent | bytes) -> None:
    """As the store's relay does: keyed by kind:hash, idempotent, in order."""
    producer = Producer({"bootstrap.servers": kafka, "enable.idempotence": True})
    for event in events:
        if isinstance(event, bytes):
            producer.produce(BLOCKLIST_TOPIC, event, b"card:junk")
        else:
            producer.produce(BLOCKLIST_TOPIC, event.model_dump_json(), blocklist_key(event))
    assert producer.flush(10) == 0


def syncer(kafka: str, redis_url: str) -> BlocklistSync:
    sync = blocklist_sync.create(Settings(redis_url=redis_url, kafka_bootstrap_servers=kafka))
    sync.start()
    return sync


def until_ready(sync: BlocklistSync, limit: int = 20) -> None:
    for _ in range(limit):
        sync.step(timeout=0.5)
        if sync.ready:
            return
    raise AssertionError("the copy never caught up with the topic")


def members(store: redis.Redis, kind: str) -> set[bytes]:
    return store.smembers(history.blocklist_key(kind))  # type: ignore[return-value]


def test_the_copy_is_the_topic_read_to_its_end(
    kafka: str, topic: None, store: redis.Redis, redis_url: str
) -> None:
    publish(kafka, change("card", CARD, True), change("user", USER, True),
            change("card", CARD, False))  # fmt: skip
    sync = syncer(kafka, redis_url)

    until_ready(sync)

    assert members(store, "card") == set()  # blocked, then removed: the last word counts
    assert members(store, "user") == {USER.encode()}
    assert store.get(history.BLOCKLIST_POSITION_KEY) == b"3"
    assert store.exists(history.BLOCKLIST_READY_KEY)
    sync.close()


def test_an_empty_topic_is_ready_at_once(
    kafka: str, topic: None, store: redis.Redis, redis_url: str
) -> None:
    sync = syncer(kafka, redis_url)
    until_ready(sync)
    assert store.get(history.BLOCKLIST_POSITION_KEY) == b"0"
    sync.close()


def test_new_changes_arrive_and_a_restart_goes_on_from_redis(
    kafka: str, topic: None, store: redis.Redis, redis_url: str
) -> None:
    publish(kafka, change("user", USER, True))
    first = syncer(kafka, redis_url)
    until_ready(first)
    publish(kafka, change("card", CARD, True))
    for _ in range(10):
        if first.step(timeout=0.5):
            break
    assert members(store, "card") == {CARD.encode()}
    first.close()

    store.srem(history.blocklist_key("user"), USER)  # would come back if read again from 0
    second = syncer(kafka, redis_url)
    assert second.position == 2 and second.ready
    second.step(timeout=0.5)
    assert members(store, "user") == set()  # not read again: it went on from offset 2
    second.close()


def test_redis_coming_back_empty_rebuilds_the_copy(
    kafka: str, topic: None, store: redis.Redis, redis_url: str
) -> None:
    publish(kafka, change("card", CARD, True))
    sync = syncer(kafka, redis_url)
    until_ready(sync)

    store.flushdb()  # a Redis restart: compose's keeps nothing
    sync.step(timeout=0.5)  # sees the copy gone, starts from offset 0
    until_ready(sync)

    assert members(store, "card") == {CARD.encode()}
    assert store.exists(history.BLOCKLIST_READY_KEY)
    sync.close()


def test_a_copy_emptied_mid_batch_is_not_written_over(
    kafka: str, topic: None, store: redis.Redis, redis_url: str
) -> None:
    """The script writes only on top of the position this process wrote last."""
    publish(kafka, change("card", CARD, True))
    sync = syncer(kafka, redis_url)
    until_ready(sync)
    publish(kafka, change("user", USER, True))
    store.flushdb()  # between reading the batch and writing it

    for _ in range(10):
        sync.step(timeout=0.5)
    assert members(store, "card") == {CARD.encode()}  # rebuilt, not just the last batch
    assert members(store, "user") == {USER.encode()}
    sync.close()


def test_a_message_that_breaks_the_contract_goes_to_the_dead_letter_topic(
    kafka: str, topic: None, store: redis.Redis, redis_url: str
) -> None:
    publish(kafka, b'{"event_type": "blocklist.changed", "payload": {"kind": "email"}}',
            change("user", USER, True))  # fmt: skip
    sync = syncer(kafka, redis_url)
    until_ready(sync)
    assert members(store, "user") == {USER.encode()}  # moved past it
    sync.close()

    consumer = Consumer({"bootstrap.servers": kafka, "group.id": f"test-{uuid.uuid4()}",
                         "auto.offset.reset": "earliest"})  # fmt: skip
    try:
        consumer.subscribe([DEAD_LETTER_TOPIC])
        message = None
        deadline = time.monotonic() + 30
        while message is None and time.monotonic() < deadline:
            message = consumer.poll(1)
    finally:
        consumer.close()
    assert message is not None and message.error() is None
    assert b'"kind": "email"' in (message.value() or b"")
    assert dict(message.headers() or [])["offset"] == b"0"
