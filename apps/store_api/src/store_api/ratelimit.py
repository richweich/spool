"""Fixed-window rate limits in Redis.

Each (limit, key) pair is a counter that expires at the end of its window: INCR, and on the
first hit EXPIRE, in one MULTI so a counter never outlives its window. Simple and cheap; the known
weakness is a burst straddling two windows (up to 2x the limit), acceptable for login.

Fail open: if Redis is unreachable, requests are allowed and ratelimit_unavailable_total counts
them. Brute-force protection pauses, logins keep working (and argon2 still slows guessing).
Redis is deliberately not part of /readyz: it is optional for serving requests.
"""

import hashlib
from dataclasses import dataclass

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


class RateLimiter:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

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
            self._unavailable(limit, exc)
            return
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
            return
        if count is not None and int(count) >= limit.max_hits:
            self._reject(limit, ttl)

    async def reset(self, limit: Limit, identifier: str) -> None:
        try:
            await self._redis.delete(self._key(limit, identifier))
        except RedisError as exc:
            self._unavailable(limit, exc)

    @staticmethod
    def _unavailable(limit: Limit, exc: RedisError) -> None:
        UNAVAILABLE.inc()
        log.warning("ratelimit_unavailable", limit=limit.name, error=type(exc).__name__)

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
