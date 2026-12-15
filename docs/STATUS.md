# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout. Payments work end to end; `/pay` retries are idempotent.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-15, third: #59 merged)
- My `(you)` task: `Idempotency-Key` on `/pay`. A retry with the same key gets the first answer
  (one charge); same key, other request: 409; only 200s saved; 24 h TTL. ADR-0012.
- I designed it (Postgres, same transaction, columns, the lock trace) and drafted `pay()`;
  Claude wrote the model, fixed my draft and wrote the 8 tests, on request.
- S2 drill done and logged: lookup moved below the status check, the replay tests caught it.

## Next up
- Claude: confirmation emails from the worker (Mailpit); then Playwright e2e; then S3.
- Or the open `/pay` items: a retry with a different card hits Stripe's `IdempotencyError` (a
  500 today); rate-limit `/pay`; cart edits after checkout.

## In progress / half-done
- (nothing) `main` is clean and green. No containers running, Docker Desktop running.

## My open `(you)` tasks
- (none in S2) Next: S3 shipment state machine.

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
- Idempotency (mine, fixed by Claude): the bugs in my draft (lookup order, expired row hitting
  the unique key, `sha256_hex` misuse); why hash the parsed body; why not Redis (ADR-0012).
- `?next=` open-redirect check (`safeNextPath`): which inputs would escape the site?
- Habit: ADR-0010 trade-off still owed.
