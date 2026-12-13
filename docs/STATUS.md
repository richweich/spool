# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout. The API can take payments; the web payment step is next.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-12, second session: #50, #51 merged)
- #50 `POST /orders/{id}/pay` behind `PaymentProvider` (`FakeProvider`), `payments` table (one per
  order). Paid closes the cart; declined gives back the promo use, generic message; 3DS returns
  the client secret. `STORE_API_PAYMENT_PROVIDER` is required.
- #51 `StripeProvider` on stripe-python 17.1.0; `sk_test_` keys only. `make stripe-check` against
  the real sandbox: 6/6 (success, declines, 3DS, idempotent repeat, unknown token).

## Next up
- Web: "Place order" calls checkout, then the Payment Element (`pk_test_` key) and `/pay`,
  including `stripe.handleNextAction` for 3DS. Compose switched to `STORE_PAYMENT_PROVIDER=stripe`.
- Then webhooks (`webhook_events`, Stripe CLI forwarding) to finish `requires_action` orders.

## In progress / half-done
- (nothing) `main` is clean and green. Compose stopped, Docker Desktop running.

## My open `(you)` tasks
- S2: `Idempotency-Key` handling on `/pay` and its test (the spot is marked in `orders_api.py`).

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).
- Countries and shipping: ADR-0010 (Claude's call; I still owe the trade-off statement).
- Stripe sandbox tests are opt-in (`make stripe-check`); CI never holds a Stripe key.

## Open questions and blockers
- A sandbox secret key was pasted in chat on 2026-12-12 and rolled; the old one expires by
  2026-12-19. Never paste keys in chat: `! echo ... >> .env`.
- AWS CLI has no credentials configured locally (fine until Phase 10).
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- Argon2 vs SHA-256 (asked twice); test isolation; rewrite baked at build time; `NULLS NOT DISTINCT`.
- `carts.py` (Claude's): adopt vs merge, what `FOR UPDATE` protects, why the savepoint.
- One live order per cart (ADR-0011); promo on the cart, rounding down, one error for bad codes.
- `checkout_api.py` (Claude's): `expected_total_cents`, the cart lock, the one-`UPDATE` promo
  reservation, the composite FK. Promo uses as a counter: right call?
- `orders_api.py` and `stripe_provider.py` (Claude's): the three double-charge layers, why the
  provider is called while holding a row lock (and its cost), why two calls (preview, confirm).
- `?next=` open-redirect check (`safeNextPath`): which inputs would escape the site?
- Habit: ADR-0010 trade-off still owed.
