# ADR-0023: Gift card money is reserved when the order is placed

Date: 2026-12-30. Status: accepted, built in the same PR.

## Context
A shopper types a gift card code on the checkout page. The original plan was an endpoint on the
order, `POST /orders/{id}/gift-card`, that reserves the money as soon as the code is entered. But
our checkout creates the order when the customer clicks "Place order" and pays it right after, so
while they type the code there is no order to reserve for.

## Decision
The code travels with the quote and with checkout. The quote says what the card covers and what is
left for the payment card, and holds nothing. Checkout creates the order and reserves the money in
one transaction. `orders.settle` then spends it (paid) or gives it back (declined), and replacing
an unpaid order gives it back too.

- The request says what the customer was shown (`expected_cents`). If the card covers another
  amount by then, checkout answers `409 total_changed`, as it does for a changed price.
- An order the gift card covers completely is paid through `/pay` like any other, without a
  payment card and without calling the provider. One place decides that an order is paid, and the
  risk check (S6) goes in front of it.
- A gift card can't pay for gift cards: stolen money could hop from card to card.
- Stripe can't charge less than $0.50. If less than that would be left, the gift card pays a few
  cents less, and they stay on it.
- `reserve` locks the card with `FOR NO KEY UPDATE`, not `FOR UPDATE`. Adding a ledger entry makes
  its foreign key check share the card's row. With the stronger lock, two checkouts that each
  released an old hold on one card and then reserved would deadlock (a test reproduces it).

## Alternatives
- **Reserve when the code is entered.** "-$50" on the page would be a promise. But the order would
  have to exist earlier and change its amounts afterwards, and everyone who leaves the page would
  keep money locked up.

## Consequences
- The user asked which is preferable; Claude recommended this and gave the reason: an order should
  hold money only when someone is actually buying, and its amounts never change once it exists.
- The balance can drop between the quote and the click. The customer sees a new total, not a
  surprise charge.
- A hold can still outlive its customer: an abandoned 3D Secure, or a payment whose answer was
  lost. That customer can carry on (their own hold counts as available to them), but the card
  looks empty anywhere else until the order is replaced. The worker will have to end such orders
  after a while (ROADMAP, S4).
- Quote and checkout both tell whether a code is valid, so both count wrong codes per customer and
  IP, also while Redis is down.
