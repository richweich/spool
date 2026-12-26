# ADR-0015: One PaymentIntent per order, created and saved before it is confirmed

Date: 2026-12-26. Status: accepted, built the same day.

## Context
Today `/pay` creates and confirms the PaymentIntent in one Stripe call, with the idempotency key
`order-{id}`, and saves the `payments` row only after Stripe answers. Two problems follow when
that call times out (503 to the customer, nothing saved):
- The customer retries with **another card**: same key, different parameters, so Stripe answers
  `IdempotencyError`, which we don't handle (a 500). The order is stuck until the key expires
  on Stripe's side (24 h).
- If the first card **was** charged during the timeout, no `payments` row exists, so the
  webhook for it finds nothing, retries for about 30 minutes, and gives up. Money taken, order
  not paid.

## Decision
Split the call in two:
1. Create (or fetch) the order's one PaymentIntent with the key `order-{id}`, amount and
   currency, no card yet. Save its ID in `payments` (status pending) and commit.
2. Confirm that PaymentIntent with the ConfirmationToken. A retry, with the same card or
   another, confirms the same intent. If it already succeeded, Stripe says so, and the order is
   marked paid instead of charging again.

## Alternatives
- **Keep one call and the key per order; turn `IdempotencyError` into a clear 409.** Never
  double-charges, but the customer is stuck for up to a day and a charge made during the
  timeout is still invisible to us.
- **A key per attempt (`order-{id}-{token}`).** The retry with another card works, but if the
  first card was charged during the timeout, the second one is too: a double charge unless
  someone notices and refunds.

## Consequences
- No double charge and no stuck order (the trade-off I stated: C over A buys both).
- Two Stripe calls per payment instead of one: a little more latency.
- `payments` gets a row before its outcome is known: a new status (e.g. `pending`) and every
  reader of `payments` must allow it. The unique `order_id` stays: still one payment per order.
- The webhook can always find the payment, since the row exists before money moves.
- The fake provider needs the same two steps, so tests keep matching Stripe's behavior.

## What the sandbox showed (2026-12-26, `make stripe-check`)
- Confirming an intent that already succeeded, with another card: refused with
  `payment_intent_unexpected_state`. We fetch the intent and report the earlier attempt; the
  second card is not charged (`amount_received` stays the order's amount).
- After a decline, the same intent accepts another card and succeeds.
- While 3D Secure is unfinished, another card **replaces** it and is charged; the abandoned
  attempt never is. One charge either way, so `/pay` treats it like any new attempt. The fake
  provider was changed to match.
- One idempotency key with different parameters (e.g. other metadata) is refused, even for a
  create without a card: the key `payment-{order_id}` must always come with the same amount,
  currency and metadata, which an order guarantees.
