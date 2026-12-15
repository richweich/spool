# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout. Payments work end to end, 3D Secure included (webhooks).
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-14, second session: #55 merged)
- `POST /webhooks/stripe`: signature + 5-minute replay window, stored once in `webhook_events`.
  A test caught the replay hole (stripe-python skips the timestamp check without a tolerance).
- New `store-worker` (Compose service): applies events with `FOR UPDATE SKIP LOCKED`, backoff
  retries, `failed` for a person. `orders.settle` holds the allowed order moves for /pay and it.
- Checked against the sandbox: 3DS card, `make stripe-listen` forwarded the event, order `paid`.

## Next up
- **First, me:** put the webhook secret in `.env`, or `make up` refuses to start (stripe mode):
  `! echo "STORE_STRIPE_WEBHOOK_SECRET=$(stripe listen --print-secret)" >> .env`
- Then: `GET /orders/{id}` and poll it from "We're confirming your payment" (the page never
  learns the webhook's answer today). Or the order state machine tests (`orders.settle`).

## In progress / half-done
- (nothing) `main` is clean and green. Compose stopped, Docker Desktop running.

## My open `(you)` tasks
- S2: `Idempotency-Key` handling on `/pay` and its test (the spot is marked in `orders_api.py`).

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).
- Countries and shipping: ADR-0010 (Claude's call; I still owe the trade-off statement).
- Stripe: sandbox keys only, `make stripe-check` is opt-in; cards only, no Link.

## Open questions and blockers
- Old sandbox secret key (pasted in chat 2026-12-12) expires 2026-12-19; set it to expire now.
- Stripe CLI is logged in (Richwei Chea sandbox); v1.56.3 is available (`brew upgrade stripe`).
- Docker Desktop keeps coming back "manually paused"; `docker desktop restart` clears it.
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- Argon2 vs SHA-256 (asked twice); test isolation; rewrite baked at build time; `NULLS NOT DISTINCT`.
- `carts.py` (Claude's): adopt vs merge, what `FOR UPDATE` protects, why the savepoint.
- One live order per cart (ADR-0011); promo on the cart, rounding down, one error for bad codes.
- `checkout_api.py`, `orders_api.py`, `stripe_provider.py` (Claude's): `expected_total_cents`, the
  locks, the three double-charge layers, preview then confirm. Promo uses as a counter?
- `payment-step.tsx` (Claude's): token before checkout; Stripe.js only at checkout vs every page.
- Webhooks (Claude's): why store-then-process, why decide from our state not event order, what
  `SKIP LOCKED` buys. I predicted a contradicting event is "ignored"; it is kept as `failed`. Why?
- `?next=` open-redirect check (`safeNextPath`): which inputs would escape the site?
- Habit: ADR-0010 trade-off still owed.
