# ADR-0024: Voiding a gift card leaves unpaid orders alone

Date: 2026-12-30. Status: accepted, built in the same PR.

## Context
An admin voids a gift card: it was reported stolen, or bought with a stolen payment card. What is
left on it is taken back. But some of its money may be on hold for an order that isn't paid yet
(ADR-0023). If that order is then declined or abandoned, its money goes back to the card, and a
card that everyone believes is dead can be spent again. A test run showed exactly that.

## Decision
A void marks the card (`gift_cards.voided_at`) and takes what is free now. An order that holds
money may still be paid. If it isn't, the money it gives back is voided in the same transaction.

- The mark also stops the customer's next checkout from reusing what their unpaid order holds.
- A void locks the card with `FOR UPDATE`, stronger than `reserve`'s lock. A release adds its
  ledger entry first (whose foreign key check shares the card's row) and looks at the mark after
  that. So whichever comes second waits and sees the other. `release` needs no lock of its own,
  which could make two customers who swap cards deadlock.
- A card that wasn't sent yet is canceled instead: its email never goes out. The worker locks a
  card while it sends the code, so a void can't be overwritten halfway.
- Only an admin can do it, with a reason, recorded in the append-only `audit_log`.

## Alternatives
- **Cancel the unpaid orders too.** Nothing more would be spent, but it means canceling a payment
  at Stripe, which can fail, or find that the payment already went through.

## Consequences
- The trade-off I stated: **it's simpler and doesn't depend on Stripe.**
- A thief who is already at checkout when the card is voided can still finish that one order.
- A void isn't undone. If it was a mistake, the customer gets a new card.
- Disputes use the same rule: a real dispute (not a bank's inquiry) voids every card the order
  bought, without an admin. That locks several cards at once, which can deadlock with a customer
  who swaps those same cards at that moment. Postgres ends one of the two: the
  worker tries again by itself, a customer gets an error and has to click again.
