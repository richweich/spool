# ADR-0031: A reviewer blocks what they tick; the store keeps the blocklist, PayGuard copies it

Date: 2027-01-02. Status: accepted, built in two PRs: the store side (#120), then PayGuard's
copy (`payguard-blocklist-sync`).

## Context
PayGuard's decision service already checks a blocklist on every `/decide`: card, device,
account and address, each as the keyed hash the store sends (ADR-0027). Nothing writes to it.
The first writer is a person rejecting a review. A reject says "I think this is fraud", and a
fraudster who is only rejected comes back with the same card the next day.

Two questions: what does a reject put on the blocklist, and where does the blocklist live?
ADR-0027 left a condition: compose's Redis keeps nothing across a restart, which is fine for
velocity windows but not for a blocklist. Once a person writes to it, its source of truth must
be durable.

## Decision
**What a reject blocks: the reviewer chooses, on each reject.** The reject form has "If
rejected, also block" boxes. Card and account are ticked, device and address are not:
- Card and account point at the fraudster. A stolen card is refused on any account next time.
  A throwaway account can't check out again.
- A device or an address is often shared: a family laptop, a dorm, a parcel forwarder. Blocking
  one by default would refuse innocent people, so a reviewer ticks those on purpose.
- The store's reject at the deadline blocks nothing: nobody judged the order (ADR-0029).
- An admin can remove an entry, with a note (`/admin/blocklist`). Every add and removal has an
  `audit_log` row.

**Where it lives: the store's Postgres is the source of truth, and PayGuard keeps a copy in
Redis.**
- A `blocklist` table holds the same hashes PayGuard matches on, with the rejected order, who
  added it and when, and who removed it and when. At most one active entry per kind and hash.
  A removal keeps the row, and blocking the same thing again makes a new one.
- Each add or removal writes a `blocklist.changed` event to the outbox, in the same
  transaction. The event carries the entry's whole state (`blocked` true or false), not a
  change.
- The events go to their own topic, `store.blocklist`, which is **compacted** and keyed by
  `kind:hash`. Kafka keeps at least the latest message per key for good, instead of deleting by
  age like `store.events` (7 days). Reading the topic from the start gives the whole blocklist
  as it is now. It has one partition.
- For "the last message per key is the newest" to hold, the relay no longer marks a confirmed
  row as sent if an earlier row with the same key failed in that batch. That row goes out
  again after the failed one. Kafka gets a duplicate, and the order per key is kept.
- PayGuard's `payguard-blocklist-sync` (`serving/blocklist_sync.py`, its own process in the
  decision service's image) consumes `store.blocklist` into its Redis sets. It keeps its read
  position in Redis, not in Kafka's committed offsets, and writes it in the same Lua script as
  the SADD/SREMs, which only writes on top of the position this process wrote last. If Redis
  comes back empty, the position is gone too, so the sync reads the topic from the start and
  rebuilds the copy. Until it has read the whole topic, `/decide` and `/readyz` answer 503 and
  the store's fallback decides (ADR-0028). A blocklist half loaded would let blocked cards
  through without saying so. Applying a whole state is idempotent, so the relay's duplicates
  need no `event_id` bookkeeping. A message that breaks the contract goes to
  `store.blocklist.dlq`.

## Alternatives
- **B. Every reject blocks all four.** It catches more repeat fraud, but it refuses everyone
  who shares a device or an address with one fraudster, with no person choosing to.
- **C. Every reject blocks only the card.** Little collateral, but a fraudster switches to the
  next stolen card on the same account and device.
- **PayGuard reads the blocklist from the store's API at startup.** That works, but PayGuard
  would need the store to be up before it can start, plus a service token, and it is a second
  way in next to the events.
- **Turn on Redis persistence (AOF).** It survives a restart, but not a lost volume or a new
  Redis, and Redis would become the only copy of a person's decisions.
- **Send the events on `store.events`.** Seven days of retention can't rebuild a blocklist
  older than a week.

## Consequences
- The trade-off: **a reviewer's "this is fraud" stops the same card and account at once, and a
  shared device or address is blocked only when a person means it. The price is a table, a
  topic and a copy to keep in step, and a store that blocks nothing if reviewers forget to
  tick.**
- I agreed with Claude's recommendation (A) without stating my own reason. Review queue.
- On the real Stripe sandbox every payment with test card 4242 has one fingerprint. Rejecting
  an order with "Card" ticked there blocks 4242 for everyone, until someone removes the entry.
  The fake provider gives every checkout a card of its own (`fake_visa.<suffix>`), so the e2e
  tests don't meet this.
- The device blocked is the one the order was placed from (`orders.device_id`), which is what
  PayGuard saw unless the customer paid from another browser.
- Tried on the running stack: restarting Redis gave "redis down", then "blocklist loading",
  then "loaded" with all 19 entries about 1.5 s later.
- `GET /blocklist/{kind}/{hash}` on the decision service says whether its copy blocks a hash:
  how the e2e test waits for a change to reach PayGuard, and how an operator checks one.
- A reject of an order with no card (gift cards paid it all) or no address can't block those
  kinds: the form greys them out, and the API answers 409 `nothing_to_block` before it changes
  anything.
