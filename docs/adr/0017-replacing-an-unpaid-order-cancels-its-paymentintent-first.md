# ADR-0017: Replacing an unpaid order cancels its PaymentIntent at Stripe first

Date: 2026-12-26. Status: accepted, built the same day.

## Context
The web's "Place order" always checks out, then pays. Checking out again replaces the cart's
order that isn't paid yet (ADR-0011). ADR-0015 made a retry safe **on the same order**: the
order's one PaymentIntent is confirmed again, and Stripe never charges it twice. But the web never
retries on the same order. After a lost answer (Stripe charged the card, our call timed out,
the customer saw "try again"), the retry was a new checkout:
- the old order was canceled in our database, though its PaymentIntent had succeeded;
- the new order got a new PaymentIntent, and the second card was charged too;
- the webhook for the first charge found a canceled order and was stored as `failed`.

A double charge, reproduced against the running store (fake provider: two orders, one
`canceled` with a charged payment, one `paid`). The `/pay` tests missed it because they call
`/pay` directly; only the web's flow goes through checkout again.

Separately: an order waiting for 3D Secure was never replaced, so a customer who closed the tab
during the bank's check had a cart that could never be checked out again (Stripe sends no event
for an abandoned 3D Secure).

## Decision
Before an unpaid order (`pending_payment` or `requires_action`) that has a PaymentIntent is
replaced, checkout cancels that intent at Stripe:
- **canceled**: it can never be charged now. The payment becomes `canceled`, the order
  `canceled`, its promo use is given back, and the new order is created.
- **already succeeded** (Stripe refuses the cancel): the order is marked paid (cart closed,
  confirmation email queued) and checkout answers `409 order_paid`. The web shows that order's
  thank-you page.
- **Stripe doesn't answer**: 503, nothing is replaced. The customer tries again.

The talk to Stripe is committed at once, then the cart lock is taken again and the cart looked
at once more. An order with no PaymentIntent yet is canceled in the checkout's own transaction,
without calling Stripe.

Also: every path that changes an order now locks its **cart first, then the order**
(`orders.lock_cart_and_order`). Checkout locked cart then order while `/pay` and the webhook
worker locked order then cart (via `settle("paid")`), so two of them on one cart could deadlock.

## Alternatives
- **Never replace an order that has a PaymentIntent; the web retries `/pay` on it.** No call to
  Stripe at checkout, but the cart is blocked until we learn how the intent ended. If Stripe never
  received the confirm, no webhook ever comes, so this needs a timed sweeper in the worker too.
- **Retrieve the intent, replace the order only if it wasn't charged.** A read isn't a decision:
  a confirm still in flight at Stripe can succeed just after the read. Still a double charge.

## Consequences
- The trade-off I stated: **A, cancel at Stripe is atomic, so no double charge.** After a
  successful cancel the intent refuses every later operation (checked in the sandbox).
- Checkout calls Stripe only when the replaced order has a PaymentIntent, i.e. after an
  attempt that failed, timed out or waits for 3D Secure. Then it is one more call, and a Stripe
  outage makes that checkout a 503.
- An abandoned 3D Secure no longer blocks the cart: checking out again cancels it. If the bank
  check did pass and only the webhook is late, Stripe says succeeded and the order is paid.
- New payment status `canceled` (migration `8d2f4b6a1c57`).
- `/pay` on a replaced order answers `409 order_canceled`.
- A fake payment met by the Stripe provider (local dev switches providers) is treated as
  canceled: fake payments never move money.
