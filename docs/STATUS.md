# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout. Payments work end to end in the browser, 3DS included.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-15: #57 merged)
- `GET /api/orders/{id}` (owner only). After 3D Secure the page polls it every 2 s for a minute:
  thanks, "bank declined" with back to checkout, or "bank is slow". Browser-checked: the 3DS card
  ends on the thanks by itself.
- Stripe's MCP tools are connected to this Claude session (sandbox only). They found an old 3DS
  order paid on Stripe but stuck here (from before webhooks); `stripe events resend` fixed it.

## Next up
- My `(you)` task: `Idempotency-Key` on `/pay`, then the S2 drill (same key twice: one charge;
  same webhook twice: processed once).
- Or Claude: confirmation emails from the worker (Mailpit); then Playwright e2e; then S3.

## In progress / half-done
- (nothing) `main` is clean and green. Compose stopped, Docker Desktop running.

## My open `(you)` tasks
- S2: `Idempotency-Key` handling on `/pay` and its test (the spot is marked in `orders_api.py`).

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).
- Countries and shipping: ADR-0010 (Claude's call; I still owe the trade-off statement).
- Stripe: sandbox keys only (all three in `.env`), cards only, no Link; `make stripe-check` opt-in.

## Open questions and blockers
- Old sandbox secret key (pasted in chat 2026-12-12) expires 2026-12-19; set it to expire now.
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
- `?next=` open-redirect check (`safeNextPath`): which inputs would escape the site?
- Habit: ADR-0010 trade-off still owed.
