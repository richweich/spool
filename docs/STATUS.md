# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S5 - Events. Every store event goes through the outbox to Kafka; one box left.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2027-01-01: S5 events end to end)
- Event schemas, versioned per event type (#100, ADR-0025); `outbox_events` and every event the
  store makes today (#101-#105): carts, orders, payments, disputes, shipments, gift cards.
- `store-relay` publishes the outbox to Kafka, marks rows after Kafka confirms (#106, ADR-0026).
  Kafka is now in the `store` profile (about 1 GB more RAM).
- Drill: Kafka down, 3 orders, Kafka back: 12 of 12 events arrived, none duplicated.
- session-start no longer asks for time and lists the phase's exit questions (#99).

## Next up
- S5's last box: delete published outbox rows older than Kafka's 7-day retention.
- Then S6 concept briefing (risk hook, review queue), then refunds (`charge.refunded`: partial vs
  full refund is a design decision to raise) and the risk/review/refund/password events.

## In progress / half-done
- Nothing. Compose stopped. My local DB is at `main`'s migration (`f2a9c6e1d473`).

## My open `(you)` tasks
- S6: a fraud rule. (The S5 relay loop was mine; I asked Claude to write it, see review queue.)

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).
- Stripe: sandbox keys only (all three in `.env`), cards only, no Link; `make stripe-check` opt-in.
- E2E on the fake provider (ADR-0014), required on `main`. `make e2e-up` = fake payments.
- Claude commits, pushes and squash-merges on green CI, and keeps going task to task until a
  design decision, a `(you)` task, a drill prediction or "session end".

## Open questions and blockers
- Refunds aren't handled: a refund at Stripe leaves its gift cards working (S6 box).
- Running the store myself: `make up PROFILE=store`, `make stripe-listen` for 3DS, `make down`.
  Database: pgAdmin or `psql` on `localhost:5432`, database and user `store`.
- Docker Desktop sometimes comes back "manually paused"; `docker desktop restart` clears it.
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- **Outbox relay (Claude's, was mine to write):** why mark after Kafka confirms (at-least-once),
  why no "last id" cursor, why its own process, what two relays break. Drill: my 2A was right
  for the wrong reason (traffic); duplicates come only from a crash between confirm and commit.
- ADR-0025 and ADR-0026 were Claude's picks: state the trade-offs in my own words.
- Why the hash key rides on the DB session (`Session.info`); which event IDs are hashed and why.
- **`reserve` (Claude's, was mine to write):** why the lock comes before the read, why it locks
  the card and not the ledger rows, why `FOR NO KEY UPDATE`. I skipped the drill's prediction.
- Void (ADR-0024): why `release` writes first and looks after; why a void locks harder.
- `spend` (why two rows). ADR-0023: Claude's pick and reason. Why right codes count (#88).
- Abandoned orders: why read again after the lock; why cancel at Stripe before our order.
- Argon2 vs SHA-256; test isolation; `NULLS NOT DISTINCT`; `carts.py` adopt vs merge, savepoint.
- Payments: ADR-0015 (commit between steps, lock twice), ADR-0017 (cancel beats read-then-decide).
- ADR-0018: I agreed "refuse edits during 3DS"; Claude built "cancel it". ADR-0016: outage gap.
- Gifts, shipments, webhooks, idempotency (ADR-0012), emails, e2e, `safeNextPath`.
- Habit: trade-offs still owed for ADR-0010, ADR-0018 and ADR-0020 (I picked without a reason).
