# ADR-0029: A review nobody decides is rejected a day before the card hold runs out

Date: 2027-01-02. Status: accepted, built in the same PR.

## Context
An order PayGuard (or the fallback, ADR-0028) sends to review is held, not charged: manual
capture, with the card's money authorized for 7 days (online card payments, all four brands).
Uncaptured after that, the card network releases the money and Stripe cancels the
PaymentIntent. So a review has a real deadline, and something has to happen to an order nobody
reviewed in time. Until the admin pages exist (next S6 box), no person can review anything
without calling the API, so this path is not rare.

## Decision
Every order that goes `in_review` gets a `reviews` row with `decide_by` = 6 days later
(`orders.REVIEW_FOR`). At `decide_by` the worker **rejects it itself** (`reviews.py`):
releases the hold, cancels the order, gives back gift card money, promo use and shipments, the
same as a person's reject. A day before that, `store_worker_reviews_due_soon` counts it, for an
alert (the alert rule comes with the monitoring phase).

- The store's reject has no `decided_by`, and its `review.decided` event has no
  `reviewer_id_hash`. A missed deadline is not a person saying "fraud", so the label job (Phase
  3) must not read it as one. Only a person approves: the schema and a CHECK refuse an approve
  without a reviewer.
- If Stripe is down at the deadline, the worker tries again every 5 minutes (there is a day of
  hold left), pushing `decide_by` forward.
- A person who approves after the hold ran out anyway (the worker was down) finds nothing to
  take: the capture says `canceled`, and the order is canceled.

## Alternatives
- **Approve it at the deadline:** no lost sale, but the order was held because something looked
  wrong, and nobody looked. Shipping it sends goods, and e-gift cards that can't be taken back,
  to exactly the orders we doubted.
- **Let the hold run out and react to `payment_intent.canceled`:** no code at the deadline, but
  the store learns about it from Stripe after the fact, depends on a webhook arriving, and a
  person approving on day 7 races the expiry. A day's margin is cheaper than that race.
- **Approve small orders, reject big ones at the deadline:** a second fallback policy to reason
  about, for orders nobody has looked at either way.

## Consequences
- The trade-off, in my words: **losing a sale beats shipping fraud.** A legitimate customer
  whose order nobody reviewed loses it (and the flowers' date); a fraudster never gets goods
  because we were slow.
- Reviews are now on a clock: the queue needs its SLA and "oldest open review" panel (admin
  pages, next box), and the alert needs its rule (monitoring phase).
- A rejected customer is told (decided after this ADR, same day): a neutral email, "we
  couldn't confirm your order, nothing was charged", with the hold released and gift card
  money back. Never why: a fraudster learns nothing their card statement doesn't already show,
  and a real customer isn't left waiting for an order that won't come. I agreed with Claude's
  recommendation without stating my own reason.
