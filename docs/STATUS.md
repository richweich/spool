# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout. Done when "fill a cart, pay, get an email": met.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-26: #61, #62, #63 merged)
- Confirmation emails: queued in `orders.settle` with the payment, sent by store-worker to
  Mailpit (ADR-0013). Drills: Mailpit down (paid anyway, sent on the next retry); no insert.
- Playwright e2e (`make e2e-up`, `make e2e`; CI job `e2e`): paid and declined-then-paid, email
  checked in Mailpit. Fake provider (ADR-0014); our signup limit stopped the first repeat run.
- Tests for all 27 order state machine moves. Decided ADR-0015 (PaymentIntent first).

## Next up
- Build ADR-0015: create and save the PaymentIntent, then confirm it (fixes the 500 on a retry
  with another card). Probably the whole session; Claude writes, I review.
- Then the last S2 decisions: rate-limit `/pay` (fail open or closed?); cart edits after
  checkout. Then S3.

## In progress / half-done
- (nothing) `main` is clean and green. Compose stopped, Docker Desktop running.

## My open `(you)` tasks
- (none in S2) Next: S3 shipment state machine.

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).
- Countries and shipping: ADR-0010 (Claude's call; I still owe the trade-off statement).
- Stripe: sandbox keys only (all three in `.env`), cards only, no Link; `make stripe-check` opt-in.
- E2E on the fake provider (ADR-0014). `make e2e-up` leaves the store on fake payments;
  `make up PROFILE=store` goes back to Stripe.

## Open questions and blockers
- Make `e2e` a required check on `main`? (repo ruleset; Claude can do it with my yes)
- Running the store myself: `make up PROFILE=store`, `make stripe-listen` for 3DS, `make down`.
- Docker Desktop keeps coming back "manually paused"; `docker desktop restart` clears it.
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- Argon2 vs SHA-256 (asked twice); test isolation; rewrite baked at build time; `NULLS NOT DISTINCT`.
- `carts.py` (Claude's): adopt vs merge, what `FOR UPDATE` protects, why the savepoint.
- One live order per cart (ADR-0011); promo on the cart, rounding down, one error for bad codes.
- Payments (Claude's): `expected_total_cents`, the three double-charge layers, preview then
  confirm, token before checkout, Stripe.js only at checkout vs every page (Radar).
- Webhooks (Claude's): store-then-process, decide from our state, `SKIP LOCKED`, why a
  contradicting event is kept as `failed` (I predicted "ignored"), resend as recovery.
- Idempotency (mine, fixed by Claude): my draft's bugs; why hash the parsed body; ADR-0012.
- Emails (Claude's): why build at send time, why escape, stable Message-ID; `smtplib` in a thread.
- E2E: why assert the email and not just the page; why no retries.
- `?next=` open-redirect check (`safeNextPath`): which inputs would escape the site?
- Habit: ADR-0010 trade-off still owed.
