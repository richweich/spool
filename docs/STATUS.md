# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S4 - Gift cards, not started. S3 (gifting) is closed: every box ticked.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-27: #77 to #80 merged)
- Shipment state machine, 8 moves, pure (#77). Design and first draft mine; Claude fixed it and
  wrote the tests on request.
- Fulfillment simulator in the worker (#78): paid shipments move on the injected clock, stamped
  with the time they were due (ADR-0020). Declined and replaced orders cancel their shipments.
- Engraving, from the product page to the email (#79); "Place order" disabled on a closed
  flower day (#80).

## Next up
- S4 concept briefing first: stored value, append-only ledger, reservations, row locks.
- Then the first S4 task: buy an e-gift card (recipient email, message, send date; code hashed).
  Today gift cards still ship in the parcel (ADR-0019); S4 changes that.

## In progress / half-done
- (nothing) `main` is clean and green. Compose stopped, Docker Desktop running.
- Local DB is migrated to `main`'s head; checking out an older branch fails `store-api-migrate`.

## My open `(you)` tasks
- S4, by hand: the reservation logic with a row lock, and the concurrent-redemption test.

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).
- Stripe: sandbox keys only (all three in `.env`), cards only, no Link; `make stripe-check` opt-in.
- E2E on the fake provider (ADR-0014), required on `main`. `make e2e-up` = fake payments.

## Open questions and blockers
- Running the store myself: `make up PROFILE=store`, `make stripe-listen` for 3DS, `make down`.
- Docker Desktop keeps coming back "manually paused"; `docker desktop restart` clears it.
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- Argon2 vs SHA-256; test isolation; `NULLS NOT DISTINCT`; `carts.py` adopt vs merge, savepoint.
- Payments: ADR-0015 (commit between steps, lock twice), ADR-0017 (cancel beats read-then-decide).
- ADR-0018: I agreed "refuse edits during 3DS"; Claude built "cancel it" (abandoned 3DS stuck carts).
- ADR-0016: per-replica fallback, the outage-budget gap the drill found.
- Gifts: recipient from the address book vs one-off address; `clean_text`, `clean_engraving`.
- Shipments: why the tests type the moves again; why no clock in the machine; due time vs now.
- Webhooks, idempotency (ADR-0012), emails, e2e (assert effects, no retries), `safeNextPath`.
- Habit: trade-offs still owed for ADR-0010, ADR-0018 and ADR-0020 (I picked without a reason).
