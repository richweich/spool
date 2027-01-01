# ADR-0026: The outbox relay is its own process and marks a row after Kafka confirms it

Date: 2027-01-01. Status: accepted, built in the same PR.

## Context
Store events are written to `outbox_events` in the transaction of the change they describe
(S5). Something has to move them to Kafka: read unpublished rows, send them, remember which
went out. It decides what consumers can rely on (lost events? duplicates? order?) and what a
Kafka outage does to the store.

## Decision
`store-relay` (`relay.py`): its own process from the store image, in the `store` profile with
Kafka. In a loop:

1. Lock up to 500 rows with no `published_at`, in id order, `FOR UPDATE SKIP LOCKED`.
2. Send them with an idempotent librdkafka producer (`confluent-kafka`, `acks=all`), and wait
   until Kafka confirmed or refused each one (10 s at most).
3. Set `published_at` on the confirmed rows and commit. Refused ones wait for the next batch.

- **At-least-once.** A row is marked only after Kafka has it. If the relay dies between the
  confirmation and the commit, the rows go out again: consumers deduplicate on `event_id`.
- **No cursor.** Ids are given at insert, not at commit, so a smaller id can commit after a bigger
  one was sent. Picking by `published_at IS NULL` never skips it; "after the last id" would.
- **One replica.** SKIP LOCKED makes a second relay safe (no row sent twice at once), but two
  could interleave one user's events.
- Metrics: confirmed and failed counts, how many rows wait and how old the oldest is (the number
  to alert on when Kafka is away).

## Alternatives
- **A step in the worker's loop.** No new service, but a slow or absent Kafka would hold up
  payment events, emails and shipments behind it.
- **Mark first, then send.** No duplicates, but a crash after marking loses the event, which is
  the failure the outbox exists to prevent.
- **CDC (Debezium reads Postgres's WAL).** No polling and no relay code, but it needs Kafka
  Connect, a JVM service of its own: too much for the laptop's RAM budget at this stage. The table
  stays compatible with Debezium's outbox router if we switch.
- **aiokafka, or confluent-kafka's new asyncio producer.** Native async, but aiokafka is a
  reimplementation of the protocol and the asyncio producer is new and partly marked
  experimental. librdkafka is what most Kafka clients are built on; Phase 3's consumers will use
  the same library. It blocks, so the relay waits for confirmations in a thread.

## Consequences
- The trade-off: **events are never lost, at the price of occasional duplicates and a second
  process to run.** Claude picked it when I asked it to write the relay (my `(you)` task); the
  reasoning is in the review queue for M0.
- A user's events stay in order except after a failed delivery, when the failed one goes out
  after later ones. Consumers must use `event_time`, never arrival order, for anything about time.
- Published rows are deleted by the relay once they are older than the topic's 7-day retention
  (`outbox_retention_days`, checked every 5 minutes): until then a row is how to check what was
  sent. Unpublished rows are never deleted. Added in a follow-up PR, before S7's months of history.
- The `store` profile now runs Kafka: about 1 GB more RAM.
