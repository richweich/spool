# ADR-0011: Each checkout attempt is an order; at most one live order per cart

- **Status:** Accepted
- **Date:** 2026-12-10
- **Phase:** S2 - Cart and checkout

## Context
`orders.cart_id` needed a rule for how many orders one cart can produce. The interesting case is
a declined payment followed by a retry. Card testers do exactly this: one basket, many stolen
cards, decline after decline. Two concurrent `/pay` requests must also never charge a cart twice.

## Decision
Option C, chosen by me: every checkout attempt creates its own order, and a partial unique index
`orders_one_live_per_cart` allows at most one order per cart whose status is not `declined` or
`canceled`. `pending_payment` counts as live, so a second checkout is refused before any money
moves; a new attempt first needs the previous one to fail or be canceled.

## Alternatives considered
- **A: one order per cart (`UNIQUE(cart_id)`).** Simple, but a retry reuses the order, which needs
  a `declined` → `pending_payment` transition and overwrites the attempt history card-testing
  features need.
- **B: any number of orders, no constraint.** Keeps the history, but nothing in the database stops
  two racing checkouts from both being paid.
- **C with only `paid` counted as live.** Rejected: that index fires when the order is marked
  paid, after the charge, so it detects a double charge instead of preventing it.

## Consequences
- "Declined orders on this cart in the last N minutes" is a direct query: a card-testing feature.
- The cart must stay `open` until an order is paid; STOREFRONT §4 says otherwise and gets fixed
  with the checkout PR.
- Checkout must cancel a stale `pending_payment` order before creating a new one on the same cart.
