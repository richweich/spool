# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout. Build work done; two small decisions left.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-26, second: #66 merged)
- ADR-0015 built: `/pay` creates the order's one PaymentIntent, saves it as `pending` and
  commits, then confirms it. A retry with another card after a lost answer pays once (was a
  500); a webhook for a lost answer finds the payment (was invisible).
- Sandbox (`make stripe-check`, 10/10): a second card after success isn't charged; a new card
  replaces unfinished 3D Secure (my fake had that wrong; fixed to match).
- `e2e` is now a required check on `main` (5 checks).

## Next up
- Close S2: rate-limit `/pay` (decide first: fail open or closed when Redis is down) and
  decide cart edits after checkout. Both small; I state the trade-offs.
- Then S3 (gifting): concept briefing first; my `(you)` task there is the shipment state machine.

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
- E2E on the fake provider (ADR-0014), a required check on `main` (5 checks). `make e2e-up`
  leaves the store on fake payments; `make up PROFILE=store` goes back to Stripe.

## Open questions and blockers
- Running the store myself: `make up PROFILE=store`, `make stripe-listen` for 3DS, `make down`.
- Docker Desktop keeps coming back "manually paused"; `docker desktop restart` clears it.
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- Argon2 vs SHA-256 (asked twice); test isolation; rewrite baked at build time; `NULLS NOT DISTINCT`.
- `carts.py` (Claude's): adopt vs merge, what `FOR UPDATE` protects, why the savepoint.
- One live order per cart (ADR-0011); promo on the cart, rounding down, one error for bad codes.
- Payments (Claude's): `expected_total_cents`, the double-charge layers, token before checkout,
  Stripe.js only at checkout vs every page (Radar).
- PaymentIntent first (Claude's, ADR-0015): why commit between the two steps, why lock twice,
  `earlier_attempt` and which card the payment records, the confirm idempotency key.
- Webhooks (Claude's): store-then-process, decide from our state, `SKIP LOCKED`, why a
  contradicting event is kept as `failed` (I predicted "ignored"), resend as recovery.
- Idempotency (mine, fixed by Claude): my draft's bugs; why hash the parsed body; ADR-0012.
- Emails (Claude's): why build at send time, why escape, stable Message-ID; `smtplib` in a thread.
- E2E: why assert the email and not just the page; why no retries.
- `?next=` open-redirect check (`safeNextPath`): which inputs would escape the site?
- Habit: ADR-0010 trade-off still owed.
