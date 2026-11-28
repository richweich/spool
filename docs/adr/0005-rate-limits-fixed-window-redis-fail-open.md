# ADR-0005: Rate limits: fixed windows in Redis, fail open

- **Status:** Accepted
- **Date:** 2026-11-28
- **Phase:** S1 - Skeleton

## Context
Login and signup need limits against password guessing (one account), credential stuffing (many
accounts from one source) and mass sign-ups. Counters must be shared by every store-api replica,
change atomically and expire on their own. The client IP reaches store-api through the Next.js
proxy, and later through a load balancer as well.

## Decision
- **Fixed-window counters in Redis**: `INCR`, `EXPIRE … NX` and `TTL` in one `MULTI`. Limits:
  5 failed logins per email / 15 min (counted for unknown emails too, so a 429 reveals nothing),
  30 login attempts per IP / 15 min, 10 signups per IP / hour. 429 with `Retry-After`. The
  checks run before argon2, so a refused request costs a Redis round trip, not CPU. Keys hold a
  SHA-256 of the email or IP, never the raw value.
- **Fail open.** If Redis is unreachable (250 ms timeouts), the request is allowed, a warning is
  logged and `ratelimit_unavailable_total` is incremented. Redis is **not** part of `/readyz`.
- **Client IP = the rightmost `X-Forwarded-For` entry** (`trusted_proxy_hops`, default 1).
  Entries further left are written by the client and can be anything.

## Alternatives considered
- **Fail closed** (refuse logins while Redis is down): no unprotected window, but a Redis outage
  becomes a login outage for everyone. Brute force during a short outage is still slowed by
  argon2, and the metric makes the outage visible. Rejected.
- **Redis in `/readyz`**: would pull every API replica out of rotation on a Redis blip, turning an
  optional dependency into a total outage. Rejected (readiness = what *this* service needs).
- **Sliding window or token bucket**: smoother (no 2x burst at a window edge) but more Redis work
  and harder to explain. The edge burst is harmless at these limits.
- **Counters in Postgres**: one less service, but a write per attempt on the system of record and
  manual expiry. Redis is also where online features will live.

## Consequences
- **Known gap, local only:** Next.js fills `X-Forwarded-For` only when it is absent (it does not
  append), so without a load balancer in front, a client can choose its apparent IP and dodge the
  per-IP limits. The per-email limit does not depend on the IP and still holds. The ingress
  (Phase 9) and ALB (Phase 10) append the real address and close the gap; set
  `trusted_proxy_hops` to match the number of proxies we control.
- A per-email lockout can be triggered by anyone who knows the email (a 15-minute nuisance, not
  a takeover). Device-aware limits (PR 3b) can refine this.
- `ratelimit_unavailable_total` needs an alert once monitoring exists (Phase 7).
