# ADR-0006: Event times come from an injected Clock, not the database

- **Status:** Accepted
- **Date:** 2026-11-29
- **Phase:** S1 - Skeleton

## Context
`login_events` is the store's first table of *data*: rows that later become features and training
examples (account takeover, credential stuffing). In S7 the simulator replays about 400
simulated days in minutes (backfill) and runs an accelerated clock in live demos. Every event
must then carry **simulated** time, or the history is scrambled: a 400-day backfill would stamp
every row with the same 20 real minutes. Feature windows ("logins from this device in the last
24 h"), point-in-time joins with orders, time-based train/test splits and label delays would all
be wrong. Session expiry, by contrast, has nothing to do with the data: it is about the real
browser in front of us.

## Decision
- store-api gets a `Clock` protocol (`store_api/clock.py`), injected at `create_app(clock=...)`
  and read through the `get_clock` dependency. Today the only implementation is `WallClock`
  (`datetime.now(UTC)`); S7 adds the sim clock.
- **Data timestamps** (`login_events.event_time`, `devices.first_seen`/`last_seen`, and later
  orders, shipments and outbox events) come from the Clock. These columns have no
  `server_default`, so forgetting the Clock fails the insert instead of falling back silently to
  wall time.
- **Operational timestamps** (session expiry and idle checks, `created_at` bookkeeping) stay on
  the database's `now()`, so every replica agrees on when a session expired (ADR-0002).

## Alternatives considered
- **Database `now()` everywhere:** one clock, nothing to inject, consistent across replicas. But
  it can't be fast-forwarded, so it rules out backfill. Rejected for data timestamps.
- **The client sends the time:** spoofable, and browsers' clocks are wrong. Rejected.
- **Add the Clock in S7, when it's needed:** less code today, but every table written until then
  would need retrofitting, and tests couldn't pin times. Rejected: it's a small interface now.

## Consequences
- Tests inject a fixed clock (2025-02-14) far from the wall clock, so any data timestamp taken
  from the wrong clock fails visibly.
- Two clocks in one service: a reviewer must ask "data or operational?" for each new timestamp.
  The rule is in the module docstring of `clock.py`.
- Open for S7: the Redis rate limits (ADR-0005) count in wall-clock TTL windows, and session
  lifetimes are wall time. Under an accelerated sim clock, bots will see limits and sessions on
  real time. That is probably fine (rate limits protect the real machine), but decide it then.
