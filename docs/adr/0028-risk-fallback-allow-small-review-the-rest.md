# ADR-0028: When PayGuard can't decide, allow small orders and review the rest

Date: 2027-01-02. Status: accepted, built in the same PR.

## Context
`/pay` asks PayGuard's `POST /decide` before charging (S6). The call is synchronous, inside
checkout, so it can fail: PayGuard down or unreachable, too slow, answering 503 because its
Redis is down (ADR-0027), or answering something that doesn't parse. Checkout still has to do
something with the customer in front of it.

## Decision
The store waits at most **150 ms** for the whole call (connection included), then its fallback
decides (`store_api/risk.py`):

- **Allow** a card payment of **$40 or less that buys no gift cards**.
- **Review** everything else: authorized but not captured, nothing shipped or issued until a
  person approves (the hold comes with the next S6 task; until then review proceeds like allow).
- **Never block.** An outage isn't evidence of fraud.

Every fallback decision is recorded like PayGuard's: a `risk_decisions` row with
`fallback_used` and `fallback_reason` (`timeout`, `unavailable`, `error`), a `risk.decided`
event, and the metric `store_risk_fallbacks_total{reason}`.

## Alternatives
- **Fail open (allow everything):** no lost sales, but every outage is an open door, and
  fraudsters learn to find outages (or cause them: slow PayGuard down, then buy).
- **Fail closed (block everything):** no fraud, but every sale during an outage is lost, and
  the customers it turns away are nearly all legitimate.
- **Review everything:** nothing refused, nothing lost to fraud, but the queue floods during an
  outage, flowers miss their delivery dates and authorizations expire after about 7 days.

## Consequences
- The trade-off: **a small, capped fraud exposure per order in exchange for keeping most small
  sales flowing and never turning a customer away for our outage; the price is a review queue
  that grows with the outage and delays bigger orders.** Claude recommended it; I picked it
  without stating the trade-off. Saying it in my own words is in the review queue (it is S6's
  first exit question).
- Gift cards always wait for a person in a fallback: they can't be taken back once sent.
- The cap ($40) is a constant in code: changing it changes who waits, so it goes through a PR.
- A blocked customer gets the same words as a bank decline: nothing tells a fraudster which rule
  fired, or that it was a rule at all.
