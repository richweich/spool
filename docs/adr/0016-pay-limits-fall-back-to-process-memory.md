# ADR-0016: `/pay` attempt limits fall back to process memory when Redis is down

Date: 2026-12-26. Status: accepted.

## Context
`POST /orders/{id}/pay` needs rate limits per customer, device and IP (STOREFRONT §4 step 5.1).
Card testers run lists of stolen cards through cheap orders to find the ones that work: many
attempts, mostly declined, from one account, device or IP, switching each when it gets blocked.

The limits we already have (login, signup, promo codes) are fixed windows in Redis and fail
open (ADR-0005): while Redis is down, requests go through. That is fine for login, where argon2
still slows guessing. For `/pay`, failing open means card testing is unthrottled for as long as
Redis is down, which is exactly when nobody is watching the counters.

## Decision
- **Count every `/pay` attempt**, not only declines: 10 per customer, 10 per device, 30 per IP,
  per hour (settings `pay_attempts_*`). A tester declines almost every time, so attempts and
  declines are nearly the same number, and attempts also catch a tester who stops after the
  first success. Counted before any database work; 429 with `Retry-After`, like login.
- **While Redis is unreachable, count in the API process's memory** (`LocalCounters`): the same
  fixed windows, kept in a dict per process, bounded at 20,000 keys (expired windows evicted
  first, then the oldest). `ratelimit_unavailable_total` still counts every skipped Redis check.
- Each limit says what it does when Redis is down (`Limit.when_redis_down`): `/pay` limits are
  `"local"`, login, signup and promo stay `"open"` (ADR-0005 unchanged).

## Alternatives
- **Fail open, like login.** Payments always work. While Redis is down, nothing stops card
  testing but Stripe Radar and, later, the fraud model.
- **Fail closed.** No unthrottled window, but Redis becomes part of checkout: a Redis outage
  stops every sale, and Redis would belong in `/readyz`, so a blip takes the API out of rotation.

## Consequences
- The trade-off I stated: **C keeps sales and throttling.** A Redis outage neither stops
  payments nor turns off the card-testing defense.
- **Each replica counts on its own:** with N API processes, the limit is up to N times looser
  until Redis is back. Fine at the replica counts we will run (1 locally, 2-3 on Kubernetes).
- Once Redis is back, the hits counted in memory are added to Redis's count until their window
  ends, so the outage doesn't hand out a fresh budget (the drill found that gap; fixed the same
  day). They are lost on a restart: a small gap, bounded by the window.
- A flood of distinct keys (spoofed IPs, see ADR-0005's local `X-Forwarded-For` gap) can evict
  live windows from the bounded dict. The bound is what keeps that flood from exhausting memory;
  the per-customer and per-device limits still hold.
- `make e2e-up` raises the per-IP limit: a test run pays many times from one IP.
- Login could use the same fallback later; not done, to keep ADR-0005 as decided.
