# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout. Checkout creates orders; payment (Stripe) is next.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-12: #44-#48 merged)
- #44 `POST /cart/quote`. #46 web `/checkout`: pick or add an address, server-quoted total;
  login/signup return via `?next=`. (#45 was closed by GitHub when its base branch was deleted.)
- #47 `order_items` and `shipments` tables (price and address snapshots).
- #48 `POST /cart/checkout`: order in `pending_payment`, `expected_total_cents` check, cart lock,
  re-checkout cancels the waiting order, promo use reserved. STOREFRONT §4 matches ADR-0011.
- `make down` verified for real: stops every profile.

## Next up
- Stripe sandbox (needs me): Stripe account in test mode, install the Stripe CLI, `stripe login`.
- Then "Place order" on `/checkout` calls checkout, and the payment step: `POST /orders/{id}/pay`
  with ConfirmationToken behind a `PaymentProvider` interface.

## In progress / half-done
- (nothing) `main` is clean and green. Compose stopped, Docker Desktop running.

## My open `(you)` tasks
- S2: `Idempotency-Key` handling on `/pay` and its test.

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).
- Countries and shipping: ADR-0010 (Claude's call; I still owe the trade-off statement).

## Open questions and blockers
- AWS CLI has no credentials configured locally (fine until Phase 10).
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.
- Stacked PRs: deleting the base branch on merge closes the child PR. Open children against `main`.

## Review queue (for the M0 catch-up review)
- Argon2 vs SHA-256: GPU speed, memory-hard, salt, the "id" hybrid, why 19 MiB (asked twice).
- Test isolation: which two things force re-importing the API client per test?
- Rewrite baked at build time: what concretely breaks?
- `NULLS NOT DISTINCT`: what happens without it on two plain lines of the same product?
- Carts migration and guest-cart merge (`carts.py`): both written by Claude; read them end to end.
  Why adopt vs merge, what `FOR UPDATE` protects, why the savepoint.
- One live order per cart: why `pending_payment` counts as live (ADR-0011).
- Promo: why the code lives on the cart, rounding down, one error for every bad code.
- Checkout (`checkout_api.py`, Claude's): why `expected_total_cents`, what the cart lock
  serializes, why the promo reservation is one `UPDATE`, the composite FK on `order_items`.
  Promo uses are a counter (reserve/give back), not a count of orders: is that the right call?
- `?next=` open-redirect check (`safeNextPath`): which inputs would escape the site?
- Habit: merged #44-#48 without reading them; ADR-0010 trade-off still owed.
