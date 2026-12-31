# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S5 - Events. Kafka runs in Compose; nothing publishes to it yet. S4 is finished.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-31: S4 finished, S5 started)
- S4: abandoned orders (#90), crowd drill (#91), admin void (#92, ADR-0024), disputes void gift
  cards (#93), resend a lost gift card (#94).
- S5: Kafka 4.4.0 and the topic `store.events` (#97), `make up PROFILE=stream`. Messages get their
  arrival time: with Kafka's default, 300-day-old test events were deleted within 3 minutes.
- Claude commits, pushes and squash-merges on green CI without asking, and goes on to the next
  task until a design decision, a `(you)` task or "session end" (#96).

## Next up
- **S5 concept briefing first** (not given yet): dual-write problem, transactional outbox,
  at-least-once delivery, schema versioning.
- Then the event schemas (`src/payguard/common/schemas.py`, STOREFRONT.md section 9) and the
  `outbox_events` table, written in the same transaction as the change.
- Then my part: the relay loop, by hand. Kafka joins the `store` profile with it.

## In progress / half-done
- Nothing. Compose stopped, Docker Desktop running. My local DB is at `main`'s migration
  (`c6d0f4a83b71`).

## My open `(you)` tasks
- S5: write the outbox relay loop by hand (Claude coaches). After that, S6: a fraud rule.

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).
- Stripe: sandbox keys only (all three in `.env`), cards only, no Link; `make stripe-check` opt-in.
- E2E on the fake provider (ADR-0014), required on `main`. `make e2e-up` = fake payments.

## Open questions and blockers
- Refunds aren't handled: a refund at Stripe leaves its gift cards working (S6 box added).
- Running the store myself: `make up PROFILE=store`, `make stripe-listen` for 3DS, `make down`.
  Database: pgAdmin or `psql` on `localhost:5432`, database and user `store`.
- Docker Desktop sometimes comes back "manually paused"; `docker desktop restart` clears it.
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- **`reserve` (Claude's, was mine to write):** why the lock comes before the read, why it locks
  the card and not the ledger rows, why `FOR NO KEY UPDATE`. I skipped the drill's prediction.
- Void (ADR-0024): why `release` writes first and looks after; why a void locks harder.
- `spend` (why two rows). ADR-0023: Claude's pick and reason. Why right codes count (#88).
- Abandoned orders: why read again after the lock; why cancel at Stripe before our order.
- Argon2 vs SHA-256; test isolation; `NULLS NOT DISTINCT`; `carts.py` adopt vs merge, savepoint.
- Payments: ADR-0015 (commit between steps, lock twice), ADR-0017 (cancel beats read-then-decide).
- ADR-0018: I agreed "refuse edits during 3DS"; Claude built "cancel it" (abandoned 3DS stuck carts).
- ADR-0016: per-replica fallback, the outage-budget gap the drill found.
- Gifts: recipient from the address book vs one-off address; `clean_text`, `clean_engraving`.
- Shipments: why the tests type the moves again; why no clock in the machine; due time vs now.
- Webhooks, idempotency (ADR-0012), emails, e2e (assert effects, no retries), `safeNextPath`.
- Habit: trade-offs still owed for ADR-0010, ADR-0018 and ADR-0020 (I picked without a reason).
