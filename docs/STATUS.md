# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout. Customers can pay with a card (Stripe sandbox); webhooks next.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-13/14: #53 merged)
- `/checkout` payment step: Stripe Payment Element (cards only, Link off, site-themed), then
  checkout with the quoted total, then `/pay`; 3DS via `handleNextAction`; confirmation view.
  Fake provider gets a test-card picker. Publishable key served by `GET /api/payments/config`.
- Browser-checked against the sandbox: `4242` paid, `0002` declined (generic message), 3DS card
  ends `requires_action`. Server PaymentIntent now `allowed_payment_method_types: ["card"]`.
- Local `.env` now runs Compose on `STORE_PAYMENT_PROVIDER=stripe` with both sandbox keys.

## Next up
- Webhooks: `POST /webhooks/stripe` (signature check), `webhook_events` (idempotent by event ID),
  worker processing; Stripe CLI `stripe listen` forwarding. Finishes 3DS orders, which today stay
  `requires_action` and block their cart (`order_in_progress`).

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
  Never paste keys in chat; edit `.env` with `! open -e .env`.
- Docker Desktop keeps coming back "manually paused"; `docker desktop restart` clears it.
- AWS CLI has no credentials configured locally (fine until Phase 10).
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- Argon2 vs SHA-256 (asked twice); test isolation; rewrite baked at build time; `NULLS NOT DISTINCT`.
- `carts.py` (Claude's): adopt vs merge, what `FOR UPDATE` protects, why the savepoint.
- One live order per cart (ADR-0011); promo on the cart, rounding down, one error for bad codes.
- `checkout_api.py`, `orders_api.py`, `stripe_provider.py` (Claude's): `expected_total_cents`, the
  locks, the three double-charge layers, preview then confirm. Promo uses as a counter: right call?
- `payment-step.tsx` (Claude's): token before checkout, why the page keeps the `total_changed`
  notice. Stripe.js only at checkout vs every page (Radar's fraud signals): defend the choice.
- `?next=` open-redirect check (`safeNextPath`): which inputs would escape the site?
- Habit: ADR-0010 trade-off still owed.
