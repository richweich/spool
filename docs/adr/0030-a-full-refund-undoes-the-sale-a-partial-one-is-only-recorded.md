# ADR-0030: A full refund undoes the sale; a partial refund is only recorded

Date: 2027-01-02. Status: accepted, built in the same PR.

## Context
Refunds are made in Stripe's Dashboard (there is no refund button in the store yet). Until now
the store never heard of them: an order refunded at Stripe stayed `paid`, its boxes kept
moving, and the e-gift cards it bought kept working. That is the cheapest fraud there is: buy
gift cards, refund the card payment, spend the cards. A dispute already undoes a sale
(ADR-0024); a refund did nothing.

Stripe tells us the amount of each refund and the PaymentIntent it belongs to, not which item
it was for. An order often has several items (a lamp and a gift card), and a refund can be any
amount up to what was taken, in several parts.

## Decision
- **A full refund undoes the sale**, like a lost dispute: the order becomes `refunded`, what is
  left on the gift cards it bought is voided (`gift_card.voided`, reason `refund`), and boxes
  that haven't shipped are canceled. A box on its way is gone.
- **A partial refund is only recorded**: the order becomes `partially_refunded`, and its boxes
  and gift cards stay as they are. An admin can still void a card by hand.
- Partial refunds that add up to everything taken are a full refund: the one that completes it
  undoes the sale.
- The store listens to **`refund.created`**, one event per refund, and stores each in a
  `refunds` table by Stripe's refund ID (unique), so a repeated event adds nothing. Not
  `charge.refunded`: it carries the charge's running total, so two partial refunds that arrive
  out of order, or twice, can't be told apart. Stripe recommends `refund.created`.
- `payment.refunded` is published for every refund: its own amount, `full`, and Stripe's
  `reason` (`fraudulent` is a person saying the card was stolen: a label, Phase 3).
- A refund of a disputed order leaves it disputed (the sale is undone already). A dispute after
  a partial refund disputes it. A dispute after a full refund, or a refund of money the store
  never took (in review, declined, canceled), is a conflict for a person (the event is `failed`).

## Alternatives
- **B. A partial refund also voids gift card value, up to the refunded amount.** Refunding $20
  for late flowers would take $20 off the gift card bought in the same order: a real customer
  punished for our mistake. It guesses an item from an amount.
- **C. Any refund undoes the sale.** A $5 goodwill credit would cancel every box and void every
  card in the order.
- **Listen to `charge.refunded`.** Fewer rows (compare running totals), but it can't tell a
  repeat from a new refund when events arrive out of order. See Decision.

## Consequences
- The trade-off: someone who can refund in the Dashboard could refund 90% and leave the gift
  cards working. Accepted: only staff can refund, and PayGuard scored the order before any of
  this. A partial refund is staff's judgment, not something a customer can trigger.
- The gift card part of a mixed order (paid partly with a gift card) isn't given back by a
  Stripe refund: Stripe only refunds the card. Putting that money back on the card is for an
  admin, by hand.
- Not handled yet: a refund that **fails** (`refund.failed`, e.g. a closed card) or is
  **canceled** in the Dashboard within its 30 minutes. The order stays refunded and the gift
  cards voided, which is the safe side; a person has to pay the customer another way. Roadmap
  box.
- The buyer's order API now says `voided` for a gift card whose money was taken back (by an
  admin, a dispute or a refund), instead of `issued`.
- I agreed with Claude's recommendation (A) without stating my own reason. Review queue.
