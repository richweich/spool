# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout. The cart is done; checkout is next.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-10: #36-#42 merged)
- #36 `orders.cart_id`: one live order per cart (ADR-0011). #37/#38 cart API: guest cookie, add,
  update, remove. #39 web cart: add to cart, header badge, `/cart`; `/auth/csrf` now 200 + null
  for visitors. #40 guest-cart merge at login (my `(you)` task, written by Claude on request).
  #41 promo codes on the cart. #42 countries, flat shipping, saved addresses (ADR-0010).
- Browser-checked: visitor cart, merge on login, promo codes, phone width.

## Next up
- `/cart/quote` and the checkout page: pick or add an address, show shipping and total.
- Then Stripe sandbox (needs me): create a Stripe account in test mode, install the Stripe CLI,
  `stripe login`. Then `POST /cart/checkout` (fix STOREFRONT §4 first, see ROADMAP).

## In progress / half-done
- (nothing) `main` is clean and green. Compose `store` profile stopped.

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

## Review queue (for the M0 catch-up review)
- Argon2 vs SHA-256: GPU speed, memory-hard, salt, the "id" hybrid, why 19 MiB (asked twice).
- Test isolation: which two things force re-importing the API client per test?
- Rewrite baked at build time: what concretely breaks?
- `NULLS NOT DISTINCT`: what happens without it on two plain lines of the same product?
- Carts migration and guest-cart merge (`carts.py`): both written by Claude; read them end to end.
  Why adopt vs merge, what `FOR UPDATE` protects, why the savepoint.
- One live order per cart: why `pending_payment` counts as live (ADR-0011).
- Promo: why the code lives on the cart, rounding down, one error for every bad code.
- Habit: skipped the predict-then-run step today; accepted ADR-0010 without stating a trade-off.
