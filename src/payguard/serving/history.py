"""Velocity history for the v0 rules, kept by the decision service itself in Redis (ADR-0027).
Phase 3's feature processor replaces this with features computed from `store.events` and the
shared feature spec; until then, this is the whole of PayGuard's memory.

One sorted set per thing being counted, scored by the request's `event_time`, for example
"cards seen on device D", member = card hash, score = when. A window count is then ZCOUNT
between `event_time - window` and `event_time`:

- **Event time, not wall clock.** Windows run on the store's clock, so they hold when the
  simulator replays a month in an hour. Upper bound `event_time` too: a replayed request sees
  only what came before it (point-in-time correct).
- **Idempotent.** Members are request IDs or hashes, so a retried request (same `request_id`)
  adds nothing. "Distinct cards" falls out of the set for free.
- **Recorded before it's read**, in one MULTI: the request counts in its own history, and two
  requests at once can't both miss each other.
- **Trimmed on write** to the longest window. EXPIRE (wall clock) only drops keys nobody writes
  again, so old cards don't stay in memory forever; it isn't part of any window.
"""

from dataclasses import dataclass
from datetime import timedelta

from redis.asyncio import Redis

from payguard.common.risk import RiskRequest
from payguard.serving.rules import History

PREFIX = "payguard:v0"
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
LONGEST = timedelta(days=30)
KEY_TTL_SECONDS = int((LONGEST + DAY).total_seconds())
BLOCKLIST_KINDS = ("card", "device", "user", "address")


def blocklist_key(kind: str) -> str:
    return f"{PREFIX}:blocklist:{kind}"


# Written by payguard-blocklist-sync together with the sets (blocklist_sync.py, ADR-0031): the
# next offset to read on `store.blocklist`, and "the copy has read the whole topic once".
BLOCKLIST_POSITION_KEY = f"{PREFIX}:blocklist:position"
BLOCKLIST_READY_KEY = f"{PREFIX}:blocklist:ready"


class BlocklistNotLoaded(Exception):
    """PayGuard's copy of the blocklist isn't loaded (Redis came back empty and the sync hasn't
    read the topic yet): a decision now would let blocked cards through without saying so."""


@dataclass(frozen=True)
class _Count:
    key: str
    member: str
    window: timedelta


def _counts(request: RiskRequest) -> dict[str, _Count]:
    """What this request adds, by the History field it feeds. Missing inputs count nothing."""
    counts: dict[str, _Count] = {}
    user, device = request.user.id_hash, request.device.id_hash
    if request.card is not None and request.card.fingerprint_hash is not None:
        card = request.card.fingerprint_hash
        counts["card_attempts_1h"] = _Count(
            f"{PREFIX}:card:{card}:attempts", str(request.request_id), HOUR
        )
        counts["users_per_card_24h"] = _Count(f"{PREFIX}:card:{card}:users", user, DAY)
        counts["cards_per_device_1h"] = _Count(f"{PREFIX}:device:{device}:cards", card, HOUR)
    if request.shipping.address_hash is not None:
        address = request.shipping.address_hash
        counts["users_per_address_30d"] = _Count(f"{PREFIX}:address:{address}:users", user, LONGEST)
    return counts


async def record_and_read(redis: Redis, request: RiskRequest) -> History:
    """Add this request to the history and read the history back, in one round trip. Raises
    BlocklistNotLoaded if the blocklist copy isn't loaded."""
    now = request.event_time.timestamp()
    counts = _counts(request)
    gift_key = f"{PREFIX}:user:{request.user.id_hash}:gift_cards"
    bought = request.order.gift_card_cents_bought
    blocklist_members = {
        "card": request.card.fingerprint_hash if request.card else None,  # may be None too
        "device": request.device.id_hash,
        "user": request.user.id_hash,
        "address": request.shipping.address_hash,
    }
    checked = [(kind, member) for kind, member in blocklist_members.items() if member is not None]

    async with redis.pipeline(transaction=True) as pipe:
        for count in counts.values():
            # GT: keep the latest time a member was seen, even if requests arrive out of order.
            pipe.zadd(count.key, {count.member: now}, gt=True)
            pipe.zremrangebyscore(count.key, "-inf", now - LONGEST.total_seconds())
            pipe.expire(count.key, KEY_TTL_SECONDS)
        if bought:
            pipe.zadd(gift_key, {f"{request.request_id}:{bought}": now})
            pipe.zremrangebyscore(gift_key, "-inf", now - LONGEST.total_seconds())
            pipe.expire(gift_key, KEY_TTL_SECONDS)
        for count in counts.values():
            pipe.zcount(count.key, now - count.window.total_seconds(), now)
        pipe.zrangebyscore(gift_key, now - DAY.total_seconds(), now)
        for kind, member in checked:
            pipe.sismember(blocklist_key(kind), member)
        pipe.exists(BLOCKLIST_READY_KEY)
        results = await pipe.execute()

    if not results.pop():
        raise BlocklistNotLoaded  # recorded all the same: the attempt happened
    reads = results[len(results) - len(counts) - 1 - len(checked) :]
    values = dict(zip(counts, reads[: len(counts)], strict=True))
    gift_members: list[bytes | str] = reads[len(counts)]
    gift_cents = sum(int(_text(member).rsplit(":", 1)[1]) for member in gift_members)
    flags = reads[len(counts) + 1 :]
    return History(
        card_attempts_1h=values.get("card_attempts_1h", 0),
        users_per_card_24h=values.get("users_per_card_24h", 0),
        cards_per_device_1h=values.get("cards_per_device_1h", 0),
        users_per_address_30d=values.get("users_per_address_30d", 0),
        gift_card_cents_by_user_24h=gift_cents,
        blocklisted=frozenset(kind for (kind, _), hit in zip(checked, flags, strict=True) if hit),
    )


def _text(member: bytes | str) -> str:
    return member.decode() if isinstance(member, bytes) else member
