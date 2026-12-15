# ADR-0012: Idempotency keys for `/pay` live in Postgres, in the payment's transaction

Date: 2026-12-15. Status: accepted.

## Context
A client that loses the response to `POST /api/orders/{id}/pay` (timeout, dropped connection)
resends it. Without help, the retry gets 409 `order_not_payable`: safe (no second charge) but
wrong, since the order was paid and the client can't tell. An `Idempotency-Key` header lets a
retry get the first answer back. Questions: where to store the saved answers, which answers to
save, and where in `pay()` to look them up.

## Decision
- **Storage:** an `idempotency_keys` table in the store database, written in the same
  transaction as the payment and the order update. Unique per `(user_id, key)`.
- **What is saved:** the request hash (method, path, parsed body), status and JSON body.
  Only 200s (a decline is a 200 and a real answer). Errors such as 503 are not saved, so a
  retry really tries again.
- **Matching:** same key and same hash: replay. Same key and another hash: 409
  `idempotency_key_reused`. Keys expire after 24 h; an expired row is replaced.
- **Placement:** after the order's `FOR UPDATE` lock, before the `pending_payment` check.

## Alternatives
- **Redis.** Fast and has TTLs, but a separate write from the payment: a crash between the
  commit and the Redis write loses the answer, and the retry gets the 409 again. Redis also fails
  open here (ADR-0005), so a Redis blip would silently disable idempotency.
- **Save every status, errors included.** Stripe does this. It would make a 503 permanent for
  that key; our clients would then need a new key to retry, which defeats the point for a
  store that retries on errors.
- **Lookup before the lock, or after the status check.** Before the lock, a concurrent retry finds
  nothing (the first request hasn't committed) and then waits on the lock anyway. After the status
  check, the retry gets the 409 back (the bug the drill reproduced).

## Consequences
- One transaction: the saved answer exists exactly when the payment does.
- The table grows with every keyed `/pay`. Expired rows are only replaced, never swept; a cleanup
  job belongs in the worker once it matters.
- The order lock already serializes requests per order, so no separate "in progress" state is
  needed. A future idempotent endpoint without such a lock would need one.
