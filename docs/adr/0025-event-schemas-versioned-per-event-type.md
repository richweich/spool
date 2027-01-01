# ADR-0025: Event schemas are versioned per event type

Date: 2027-01-01. Status: accepted, built in the same PR.

## Context
The store publishes 24 kinds of events to `store.events` (STOREFRONT.md section 9). Consumers
deploy on their own schedule: the feature processor, the Spark job that writes the `raw` Iceberg
tables, later the label job. Kafka keeps events for 7 days and the raw tables keep them forever,
so every version ever written has to stay readable. Each event carries a `schema_version`, and
the question is what that number counts.

## Decision
Each event type has its own version. `order.created` can move to v2 while `user.logged_in` stays
at v1. The models live in `src/payguard/common/schemas.py`, shared by the store and PayGuard.

- A consumer picks the model from type and version together (`"order.created/1"`). A breaking
  change adds `OrderCreatedV2` next to v1, and v1 stays for as long as anything reads it (for
  the raw tables, always).
- Strict producer, tolerant consumers. Building an event with a field the model doesn't have
  fails, so a typo fails in the store's tests. `parse_store_event` ignores fields it doesn't
  know. So adding an optional field needs no new version. Renaming or removing a field, making
  one required, or changing what one means does.
- An unknown type or version fails validation, and the consumer sends it to `store.events.dlq`.
- People, devices, IPs, addresses, emails and card fingerprints appear only as keyed hashes, and
  the schema refuses anything that isn't shaped like one. Names, emails, gift messages and
  engravings never appear. Our own order, shipment, payment and gift card IDs stay as they are,
  so a chargeback can be joined back to its order.
- The store depends on the root `payguard` package (a uv workspace member) for the models, and
  its image copies `src/payguard`.

## Alternatives
- **One version for the whole topic.** Any change bumps all 24 types. A consumer that reads only
  logins sees "v2" and can't tell whether its events changed. Its one advantage is a single
  number for "what the topic looks like", which helps only when many events change meaning at
  once, and then each of them can be bumped anyway.
- **Avro or Protobuf with a schema registry.** It checks compatibility when a schema is
  registered, not in our tests. It's one more service to run, and the roadmap leaves it as a
  stretch goal (ARCHITECTURE.md). Registries also version each record type separately, so this
  decision carries over if we move.

## Consequences
- The trade-off: **a version only changes for the consumers whose events changed**, at the cost
  of routing on two fields and testing more type-version pairs. I asked Claude for the
  recommendation instead of stating it first.
- The store's CHECK constraints and the schemas list some values twice (failure reasons,
  shipment kinds, lookup sources). A store test fails if they drift apart.
- Category slugs and provider codes (decline codes, dispute reasons) are plain strings, not fixed
  lists: a new category isn't a breaking change and mustn't send events to the dead-letter topic.
