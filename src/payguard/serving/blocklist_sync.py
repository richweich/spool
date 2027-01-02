"""PayGuard's copy of the store's blocklist (S6, ADR-0031): `payguard-blocklist-sync` reads the
compacted `store.blocklist` topic into the Redis sets `/decide` checks (`history.py`).

The store's `blocklist` table is the source of truth. Each add or removal there is a
`blocklist.changed` message keyed by `kind:hash`, carrying the entry's whole state. Kafka keeps
at least the latest message per key for good, so reading the topic from the start gives the
blocklist as it is now.

- **The read position lives in Redis, next to the sets, not in Kafka's committed offsets.** Each
  batch's SADD/SREMs and the new position are written by one Lua script, atomically. So the sets
  and the position can't disagree. If Redis comes back empty (compose's Redis keeps nothing
  across a restart), the position is gone with the data, and the sync reads the topic from the
  start again: a full rebuild, with no other signal needed.
- **Nobody writes over someone else's progress.** The script checks that the stored position is
  the one this process last wrote. If not (Redis was emptied under it, or a second sync ran),
  it writes nothing, and the process starts again from what Redis says.
- **Ready** (`BLOCKLIST_READY_KEY`) is set once the position has reached the end of the topic.
  Until then `/decide` answers 503 and the store's fallback decides: a half-loaded blocklist
  would let blocked cards through without saying so.
- **Applying is idempotent.** SADD and SREM of a whole state can be repeated, so a duplicate
  from the relay (at-least-once) changes nothing, and no `event_id` bookkeeping is needed. What
  matters is that a key's last message is its newest, which the relay keeps (relay.py).
- A message that breaks the contract goes to `store.blocklist.dlq` and is skipped.

One partition, one process: the topic is small, and one reader keeps every key in order.
"""

import signal
import time
from dataclasses import dataclass
from typing import Any

import structlog
from confluent_kafka import (
    OFFSET_BEGINNING,
    Consumer,
    KafkaException,
    Message,
    Producer,
    TopicPartition,
)
from prometheus_client import Counter, Gauge, start_http_server
from pydantic import ValidationError
from redis import Redis
from redis.exceptions import RedisError

from payguard.common.logging import configure_logging
from payguard.common.schemas import BLOCKLIST_TOPIC, parse_blocklist_event
from payguard.serving.history import (
    BLOCKLIST_POSITION_KEY,
    BLOCKLIST_READY_KEY,
    blocklist_key,
)
from payguard.serving.settings import Settings

log = structlog.get_logger(__name__)

DEAD_LETTER_TOPIC = f"{BLOCKLIST_TOPIC}.dlq"
PARTITION = 0
BATCH = 500

APPLIED = Counter("payguard_blocklist_applied_total", "blocklist.changed messages applied.")
DEAD_LETTERED = Counter(
    "payguard_blocklist_dead_lettered_total", "Messages that broke the contract, sent to the DLQ."
)
REBUILDS = Counter(
    "payguard_blocklist_rebuilds_total", "Times the copy was read again from the topic's start."
)
LAG = Gauge("payguard_blocklist_lag", "Messages on store.blocklist not in the copy yet.")
READY = Gauge("payguard_blocklist_ready", "1 once the copy has read the whole topic.")

# KEYS: position, ready, then one set per operation. ARGV: the position this process last wrote
# ("" for none), the new position, "1" to mark ready, then an "add"/"remove" and a member per
# operation. Returns "ok", or what the stored position is instead (possibly "").
_APPLY = """
local stored = redis.call('GET', KEYS[1]) or ''
if stored ~= ARGV[1] then
  return stored
end
for i = 3, #KEYS do
  local op, member = ARGV[2 + (i - 2) * 2], ARGV[3 + (i - 2) * 2]
  if op == 'add' then
    redis.call('SADD', KEYS[i], member)
  else
    redis.call('SREM', KEYS[i], member)
  end
end
redis.call('SET', KEYS[1], ARGV[2])
if ARGV[3] == '1' then
  redis.call('SET', KEYS[2], '1')
end
return 'ok'
"""


@dataclass(frozen=True)
class _Change:
    kind: str
    value_hash: str
    blocked: bool


class BlocklistSync:
    def __init__(self, redis: Redis, consumer: Consumer, dead_letters: Producer) -> None:
        self._redis = redis
        self._consumer = consumer
        self._dead_letters = dead_letters
        self._apply = redis.register_script(_APPLY)
        self.position: int | None = None  # the next offset to read; None: from the start
        self.ready = False

    def start(self) -> None:
        """Pick up where Redis says the copy is: its position, or the topic's start."""
        stored = self._redis.get(BLOCKLIST_POSITION_KEY)
        self.position = None if stored is None else int(stored)
        self.ready = bool(self._redis.exists(BLOCKLIST_READY_KEY))
        if self.position is None:
            REBUILDS.inc()
            log.info("blocklist_rebuilding")
        offset = OFFSET_BEGINNING if self.position is None else self.position
        self._consumer.assign([TopicPartition(BLOCKLIST_TOPIC, PARTITION, offset)])
        READY.set(int(self.ready))

    def step(self, timeout: float = 1.0) -> int:
        """Read one batch into Redis; how many messages it applied."""
        messages = [m for m in self._consumer.consume(BATCH, timeout) if self._usable(m)]
        if not messages and self.ready:
            # Idle: make sure Redis still has the copy. Emptied, it needs a rebuild.
            if not self._redis.exists(BLOCKLIST_READY_KEY):
                log.warning("blocklist_copy_gone")
                self.start()
            return 0
        changes = [change for m in messages if (change := self._change(m)) is not None]
        low, high = self._consumer.get_watermark_offsets(
            TopicPartition(BLOCKLIST_TOPIC, PARTITION), timeout=5, cached=False
        )
        last = messages[-1].offset() if messages else None
        read_to = last + 1 if last is not None else (self.position or low)
        ready = read_to >= high
        LAG.set(max(0, high - read_to))
        if not messages and not ready:
            return 0  # nothing fetched yet
        keys = [BLOCKLIST_POSITION_KEY, BLOCKLIST_READY_KEY]
        args: list[Any] = ["" if self.position is None else str(self.position), str(read_to)]
        args.append("1" if ready else "0")
        for change in changes:
            keys.append(blocklist_key(change.kind))
            args += ["add" if change.blocked else "remove", change.value_hash]
        result = self._apply(keys=keys, args=args)
        if result not in (b"ok", "ok"):
            log.warning("blocklist_position_moved", expected=self.position, stored=result)
            self.start()
            return 0
        self.position, self.ready = read_to, self.ready or ready
        READY.set(int(self.ready))
        APPLIED.inc(len(changes))
        if changes:
            log.info("blocklist_applied", changes=len(changes), position=read_to, ready=self.ready)
        return len(changes)

    def close(self) -> None:
        self._consumer.close()
        self._dead_letters.flush(5)

    def _usable(self, message: Message) -> bool:
        error = message.error()
        if error is None:
            return True
        log.warning("blocklist_read_error", error=error.str())
        return False

    def _change(self, message: Message) -> _Change | None:
        try:
            event = parse_blocklist_event(message.value() or b"")
        except ValidationError as error:
            self._dead_letter(message, error)
            return None
        payload = event.payload
        return _Change(payload.kind, payload.value_hash, payload.blocked)

    def _dead_letter(self, message: Message, error: ValidationError) -> None:
        """Keep the bad message where a person can look, before moving past it. If Kafka won't
        take it, raise: the batch is read again later."""
        failures: list[str] = []
        self._dead_letters.produce(
            DEAD_LETTER_TOPIC,
            message.value(),
            message.key(),
            headers={"error": str(error).encode()[:1000], "offset": str(message.offset()).encode()},
            on_delivery=lambda err, _msg: failures.append(err.str()) if err else None,
        )
        if self._dead_letters.flush(10) or failures:
            raise RuntimeError(f"dead-letter topic refused the message: {failures}")
        DEAD_LETTERED.inc()
        log.warning("blocklist_dead_lettered", offset=message.offset(), error=str(error)[:200])


def create(settings: Settings) -> BlocklistSync:
    if not settings.kafka_bootstrap_servers:
        raise ValueError("kafka_bootstrap_servers is required for the blocklist sync")
    redis = Redis.from_url(
        settings.redis_url,
        socket_timeout=settings.sync_redis_timeout_seconds,
        socket_connect_timeout=settings.sync_redis_timeout_seconds,
    )
    consumer = Consumer(
        {
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            # Only a name: no group coordination (assign, not subscribe) and nothing committed.
            # The position is kept in Redis with the data.
            "group.id": "payguard-blocklist-sync",
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
        }
    )
    dead_letters = Producer(
        {
            "bootstrap.servers": settings.kafka_bootstrap_servers,
            "client.id": "payguard-blocklist-sync",
            "enable.idempotence": True,
            "acks": "all",
        }
    )
    return BlocklistSync(redis, consumer, dead_letters)


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    start_http_server(settings.sync_metrics_port)  # /metrics; the health check reads it too
    sync = create(settings)
    stopping = False

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info("blocklist_sync_started")
    started = False
    while not stopping:
        try:
            if not started:
                sync.start()
                started = True
            sync.step()
        except (RedisError, OSError, KafkaException, RuntimeError):
            # Redis or Kafka away: start again from what Redis says once it's back.
            log.exception("blocklist_sync_failed")
            started = False
            time.sleep(1)
    sync.close()
    log.info("blocklist_sync_stopped")
