# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S3 - Gifting. 2 of 6 boxes done (gift checkout, flower dates).
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-26, third: #69 to #75 merged)
- S2 closed. `/pay` rate-limited; while Redis is down, each API process counts (ADR-0016).
- Double charge found and fixed: the web's retry is a new checkout; replacing an unpaid order
  now cancels its PaymentIntent at Stripe first (ADR-0017). Cart changes cancel it too (ADR-0018).
- CI flake was a real bug: login/signup lost text typed before the page loaded (#71).
- S3: send as a gift (#74); flowers on a chosen date, orders split into deliveries (ADR-0019).

## Next up
- S3 task 3, **my `(you)` task: the shipment state machine and its tests.** Two kinds now:
  `parcel` (carrier transit) and `flowers` (arrive on `delivery_date`). Claude gives hints only.
- Then Claude: fulfillment simulator in the worker (on the clock), then engraving.

## In progress / half-done
- (nothing) `main` is clean and green. Compose stopped, Docker Desktop running.
- Local DB is migrated to `main`'s head; checking out an older branch fails `store-api-migrate`.

## My open `(you)` tasks
- S3 shipment state machine (next).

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
- Payments: double-charge layers, ADR-0015 (why commit between steps, lock twice).
- ADR-0017: why cancel (atomic) beats read-then-decide; one lock order (cart, then order).
- ADR-0018: I agreed "refuse edits during 3DS"; Claude built "cancel it" (abandoned 3DS stuck carts).
- ADR-0016: per-replica fallback, the outage-budget gap the drill found.
- Gifts: recipient from the address book (recipient history) vs one-off address; `clean_text`.
- Webhooks, idempotency (ADR-0012), emails, e2e (assert effects, no retries), `safeNextPath`.
- Habit: trade-offs still owed for ADR-0010 and ADR-0018 (I picked 2A without stating one).
