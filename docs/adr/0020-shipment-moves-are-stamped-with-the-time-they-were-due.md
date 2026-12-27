# ADR-0020: Shipment moves are stamped with the time they were due

Date: 2026-12-27. Status: accepted, built in the same PR.

## Context
There is no warehouse, carrier or florist: the worker moves each paid shipment when its
`next_move_at` comes (`fulfillment.py`). It can be late, by a second of polling, by days if it
was down, or by a lot in simulated time when the simulator (S7) replays months in minutes. Which
time goes into `shipped_at` and `delivered_at`, and which one does the next step count from?

## Decision
The time the move was **due**. The next step counts from it as well, so one late move doesn't
push the rest back.

## Alternatives
- **The time the worker got to it.** True to what the system did, but outages, polling and
  replay speed would change the dates, and with them the features and labels built on them.

## Consequences
- I picked A (due time) on Claude's recommendation, without stating a trade-off of my own.
- The same orders give the same shipping history at any replay speed and after any downtime
  (tested: a year late, same dates).
- The dates say when a parcel should have moved, not when we recorded it. A row can be written
  long after its `shipped_at`, so the S5 events must carry both the event time and the time they
  were recorded, and consumers must expect late ones. The worker's `shipment_moved` log line has
  the real time.
- Right only because shipments are simulated. With a real carrier, the time would come from the
  carrier's own scan event.
