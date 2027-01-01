# ADR-0027: Decision service v0 keeps its own velocity history in Redis

Date: 2027-01-01. Status: accepted, built in the same PR.

## Context
S6 puts PayGuard's decision service in the store's checkout: `POST /decide`, rules only (no
model yet). The useful rules need history: how many cards one device tried in the last hour,
how many accounts used one card today, how much in gift cards one account bought. The planned
source of such features, the feature processor (Kafka → Redis, generated from the feature spec),
is Phase 3, after the feature spec exists (Phase 1).

## Decision
The decision service keeps its own history for v0 (`src/payguard/serving/history.py`). On each
`/decide` it first records the request in Redis, then reads the windows back, in one MULTI:

- One sorted set per thing counted (cards per device, accounts per card, attempts per card,
  accounts per address, gift card amounts per account), scored by the request's `event_time`.
  Windows are counted between `event_time - window` and `event_time`: simulated time, and point
  in time correct for replays.
- Members are request IDs or hashes, so a retried request counts once and "distinct" is free.
- Blocklists are Redis sets of hashes.
- When Redis doesn't answer within 50 ms, `/decide` answers 503: the store's fallback policy (next
  ADR) covers every "PayGuard can't decide", instead of a second, hidden policy in here.

The rules themselves are pure functions (`rules.py`), thresholds as constants changed by PR.

## Alternatives
- **Build a first feature processor now** (consume `store.events`, write Redis). The design we
  end up with, but it pulls Phase 3 and the Phase 1 feature spec into a store phase, and its
  counts lag the stream: the current attempt isn't in Redis yet when it's scored.
- **The store computes history from Postgres** and sends it in the request. Simplest, with a
  stateless decision service, but fraud logic lives in the store, and Phase 3 must move it out.

## Consequences
- The trade-off: **fraud logic and its memory stay in PayGuard, the current attempt and blocked
  attempts count at once (what catches card testing), at little cost; the price is code that
  Phase 3 replaces and counters defined outside the feature spec until then.** I picked Claude's
  recommendation; my reason was cost and effort for a project. The stronger reasons above are in
  the review queue to say in my own words.
- Only what reaches `/decide` is counted: logins and cart changes aren't (the request carries a
  few session counts from the store instead). Phase 3's features come from every event.
- Keys expire 31 days (wall clock) after their last write: memory hygiene only, never a window.
- Compose's Redis keeps nothing across a restart. For velocity that is acceptable (windows
  start empty again), not for a blocklist: once something writes to it (rejecting a review),
  the blocklist's source of truth must be durable (Postgres, with Redis as a copy).
- Rules-only decisions return `score: null` and `model_version: "rules/1"`.
