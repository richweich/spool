"""Fixed-window rate limits in Redis.

Each (limit, key) pair is a counter that expires at the end of its window: INCR, and on the
first hit EXPIRE, in one MULTI so a counter never outlives its window. Simple and cheap; the known
weakness is a burst straddling two windows (up to 2x the limit), acceptable for login.

If Redis is unreachable, ratelimit_unavailable_total counts the check and the limit decides:
- "open" (ADR-0005, login and signup): the request is allowed. Brute-force protection pauses,
  logins keep working (and argon2 still slows guessing).
- "local" (ADR-0016, /pay): the same fixed window is counted in this process's memory instead,
  so payments keep working and card testing is still throttled. Each replica counts on its own:
  with N replicas the limit is up to N times looser until Redis is back. Once it is, those
  in-memory hits still count until their window ends.
Redis is deliberately not part of /readyz: it is optional for serving requests.
"""

import hashlib
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import structlog
from prometheus_client import Counter
from redis.asyncio import Redis
from redis.exceptions import RedisError

from store_api.errors import ApiError

UNAVAILABLE = Counter(
    "ratelimit_unavailable_total", "Rate-limit checks skipped because Redis was unreachable."
)
REJECTED = Counter("ratelimit_rejected_total", "Requests refused by a rate limit.", ["limit"])

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Limit:
    name: str
    max_hits: int
    window_seconds: int
    # While Redis is unreachable: let requests through, or count them in this process.
    when_redis_down: Literal["open", "local"] = "open"


class LocalCounters:
    """Fixed windows in this process's memory: the stand-in for Redis while it is down.

    No lock: the event loop runs one coroutine at a time and nothing here awaits. Memory is
    bounded: when `max_keys` windows are held, expired ones go first, then the oldest. Evicting
    a live window forgets its count, which a flood of distinct keys could exploit; the bound is
    what keeps that flood from taking the process down instead.
    """

    def __init__(self, max_keys: int = 20_000, now: Callable[[], float] = time.monotonic) -> None:
        self._max_keys = max_keys
        self._now = now
        # key -> (hits, window end). Insertion order is window start order: a new window is
        # inserted at the end, which is what makes "evict the oldest" cheap.
        self._windows: dict[str, tuple[int, float]] = {}

    def hit(self, key: str, window_seconds: int) -> tuple[int, int]:
        """Count one hit; returns the hits in this window and the seconds left in it."""
        now = self._now()
        hits, ends = self._live(key, now)
        if hits == 0:
            ends = now + window_seconds
            self._make_room(now)
        self._windows[key] = (hits + 1, ends)
        return hits + 1, math.ceil(ends - now)

    def count(self, key: str) -> tuple[int, int]:
        """The hits in this key's window and the seconds left in it, without counting one."""
        now = self._now()
        hits, ends = self._live(key, now)
        return hits, math.ceil(ends - now) if hits else 0

    def reset(self, key: str) -> None:
        self._windows.pop(key, None)

    def _live(self, key: str, now: float) -> tuple[int, float]:
        hits, ends = self._windows.get(key, (0, 0.0))
        if ends <= now:
            self._windows.pop(key, None)
            return 0, 0.0
        return hits, ends

    def _make_room(self, now: float) -> None:
        if len(self._windows) < self._max_keys:
            return
        for key in [k for k, (_, ends) in self._windows.items() if ends <= now]:
            del self._windows[key]
        while len(self._windows) >= self._max_keys:
            del self._windows[next(iter(self._windows))]


class RateLimiter:
    def __init__(self, redis: Redis, local: LocalCounters | None = None) -> None:
        self._redis = redis
        self._local = local or LocalCounters()

    @staticmethod
    def _key(limit: Limit, identifier: str) -> str:
        # Hash identifiers (emails, IPs) so no personal data sits in Redis keys.
        digest = hashlib.sha256(identifier.encode()).hexdigest()[:32]
        return f"rl:{limit.name}:{digest}"

    async def hit(self, limit: Limit, identifier: str) -> None:
        """Count one hit; refuse with 429 if this one is over the limit."""
        key = self._key(limit, identifier)
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, limit.window_seconds, nx=True)
                pipe.ttl(key)
                count, _, ttl = await pipe.execute()
        except RedisError as exc:
            # A timeout can come after Redis counted the hit; counted again below, it costs one
            # attempt of this window. The strict side, for a limit.
            self._unavailable(limit, exc)
            if limit.when_redis_down == "open":
                return
            count, ttl = self._local.hit(key, limit.window_seconds)
        else:
            count, ttl = self._plus_outage_hits(key, count, ttl)
        if count > limit.max_hits:
            self._reject(limit, ttl)

    async def check(self, limit: Limit, identifier: str) -> None:
        """Refuse with 429 if the limit is already used up, without counting a hit."""
        key = self._key(limit, identifier)
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.get(key)
                pipe.ttl(key)
                count, ttl = await pipe.execute()
        except RedisError as exc:
            self._unavailable(limit, exc)
            if limit.when_redis_down == "open":
                return
            count, ttl = self._local.count(key)
        else:
            count, ttl = self._plus_outage_hits(key, int(count or 0), ttl)
        if int(count or 0) >= limit.max_hits:
            self._reject(limit, ttl)

    async def reset(self, limit: Limit, identifier: str) -> None:
        key = self._key(limit, identifier)
        self._local.reset(key)  # a count taken while Redis was down must not outlive the reset
        try:
            await self._redis.delete(key)
        except RedisError as exc:
            self._unavailable(limit, exc)

    def _plus_outage_hits(self, key: str, count: int, ttl: int) -> tuple[int, int]:
        """Add what this process counted while Redis was down, until that window ends, so Redis
        coming back doesn't hand out a fresh budget."""
        hits, seconds_left = self._local.count(key)
        return (count + hits, max(ttl, seconds_left)) if hits else (count, ttl)

    @staticmethod
    def _unavailable(limit: Limit, exc: RedisError) -> None:
        UNAVAILABLE.inc()
        log.warning(
            "ratelimit_unavailable",
            limit=limit.name,
            fallback=limit.when_redis_down,
            error=type(exc).__name__,
        )

    @staticmethod
    def _reject(limit: Limit, ttl: int) -> None:
        REJECTED.labels(limit.name).inc()
        retry_after = max(int(ttl), 1)
        minutes = -(-retry_after // 60)  # round up
        raise ApiError(
            429,
            "rate_limited",
            f"Too many attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(retry_after)},
        )
