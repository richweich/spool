# ADR-0022: Gift card balances are the sum of an append-only ledger

Date: 2026-12-28. Status: accepted, built in the same PR.

## Context
A gift card's balance changes several times: issued, held for an order, given back when the
payment fails, spent, taken back after a dispute. It is money, so we have to be able to say how a
balance came to be, and it has to stay right when orders fail halfway or run at the same time.

## Decision
Every change is a row in `gift_card_ledger`, with a signed amount and the order it was for. The
balance is the sum of the card's rows; there is no balance column. Rows are never changed or
removed, which a trigger enforces: a mistake is corrected with another entry.

## Alternatives
- **A `balance` column, updated in place.** One number to read, and a `CHECK (balance >= 0)` would
  stop overspending by itself. But each update destroys the previous value: when a balance looks
  wrong, nothing says which order changed it, or whether a failed payment gave its money back.
- **Both: a ledger and a stored balance.** Fast reads, but two places that can disagree.

## Consequences
- The trade-off I stated: **a ledger gives the full, immutable history of the data.**
- No constraint can say "the sum of these rows is never negative". Two orders could each read
  the balance and both reserve it, so every write has to lock the card's row first.
- Reading a balance adds up the card's rows. A card has a handful, so this is cheap. With
  thousands per account we would add periodic snapshots.
- The history is also data: how fast a card was drained, and by which accounts, is a fraud signal.
