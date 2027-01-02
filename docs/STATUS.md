# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S6 - Risk hook and review queue. Four boxes left, one of them mine.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2027-01-02: S6 from decision service to blocklist, #108-#121)
- Outbox cleanup after 7 days (#108). Decision service v0 with its own Redis history (#109-#110,
  ADR-0027); the store asks it before charging, with a fallback (#111, ADR-0028).
- Review: manual-capture hold (#112-#114), approve/reject and the store's reject at day 6
  (#115, ADR-0029), the neutral "couldn't confirm" email (#116), admin queue and review pages
  (#118-#119, sorted by `due_at`).
- Refunds via `refund.created`: full undoes the sale, partial is recorded (#117, ADR-0030).
- Blocklist (ADR-0031): a reject blocks what the reviewer ticks (card and account by default),
  Postgres is the truth, compacted `store.blocklist` topic, `/admin/blocklist` (#120);
  `payguard-blocklist-sync` copies it into Redis and rebuilds after a Redis restart (#121).

## Next up
- S6 in roadmap order: `refund.failed`/canceled refunds; admin view of failed webhooks and
  emails; my rule; the drill (stop the decision service mid-checkout, I predict first).

## In progress / half-done
- Nothing. Compose stopped. My local DB is at `main`'s migration (`a4c7e2f9b318`).

## My open `(you)` tasks
- S6: write one fraud rule with tests (`users_per_address_30d` is recorded with no rule yet).

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).
- Stripe: sandbox keys only, cards only, no Link; `make stripe-check` opt-in. E2E on the fake
  provider (ADR-0014), required on `main`. `make e2e-up` = fake payments.
- Claude commits, pushes and squash-merges on green CI, and keeps going task to task until a
  design decision, a `(you)` task, a drill prediction or "session end".

## Open questions and blockers
- On the Stripe sandbox every 4242 payment shares one fingerprint: a reject with "Card" ticked
  blocks 4242 for everyone until I remove it at `/admin/blocklist` (ADR-0031).
- Running the store: `make up PROFILE=store`, `make stripe-listen` for 3DS and refunds,
  `make down`. Database: `psql` on `localhost:5432`, database and user `store`.
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- Trade-offs owed in my words (I agreed with Claude's pick, no reason): ADR-0028, ADR-0030,
  ADR-0031, the reject email, and from before ADR-0010, -0018, -0020, -0025, -0026. ADR-0027: my
  reason was cost; ADR-0029: mine was "losing a sale beats shipping fraud", good.
- Blocklist: position in Redis not committed offsets, why compacted, why 503 until loaded, the
  relay's per-key hold-back. Refunds: why `refund.created` not `charge.refunded`.
- Reviews: why the deadline reject has no reviewer (labels); why a webhook `succeeded` during
  review is a conflict; Stripe's `capture_method` is fixed at creation; `due_at` ordering and no
  reviewer assignment were Claude's defaults.
- Outbox relay (Claude's, was mine): at-least-once, no cursor, own process. Drill 2A: right for
  the wrong reason. Why the hash key rides on `Session.info`.
- Gift cards: `reserve` lock order and `FOR NO KEY UPDATE` (skipped the drill prediction), void
  (ADR-0024), `spend` two rows, ADR-0023. Abandoned orders; payments ADR-0015/-0017/-0018.
- Argon2 vs SHA-256; `NULLS NOT DISTINCT`; cart adopt vs merge; idempotency (ADR-0012); e2e.
