# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S4 - Gift cards. Buying, the ledger and `reserve` are done; redeeming is next.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-28: #82 to #84 merged)
- Buy e-gift cards (#82): recipient, message, send date. The code is made when the email is sent
  and only its hash is kept (ADR-0021). No address, shipping or promo discount for gift cards.
- The ledger (#83): append-only signed entries, balance = their sum (ADR-0022).
- `reserve` (#84): locks the card, reads, checks, writes. Tested with two orders at once.

## Next up
- **Redeem at checkout** (Claude): enter a code, reserve with the order, spend when it is paid,
  release when it fails or is replaced; an order fully covered needs no card payment. Touches
  checkout, `/pay`, `orders.settle` and the webhook. Lock order: cart, order, then gift card.
- Then: balance check with strict rate limits, the concurrent-redemption drill, void.

## In progress / half-done
- Nothing calls `reserve` yet, and the gift card email already says "enter the code when you
  check out". `main` is clean and green. Compose stopped, Docker Desktop running.
- Local DB is migrated to `main`'s head; checking out an older branch fails `store-api-migrate`.

## My open `(you)` tasks
- None in S4 (the reservation was written by Claude on request). Next one: S6, a fraud rule.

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
- **`reserve` (Claude's, was mine to write):** why the lock comes before the read, why it locks
  the card and not the ledger rows, what the balance was without it.
- Argon2 vs SHA-256; test isolation; `NULLS NOT DISTINCT`; `carts.py` adopt vs merge, savepoint.
- Payments: ADR-0015 (commit between steps, lock twice), ADR-0017 (cancel beats read-then-decide).
- ADR-0018: I agreed "refuse edits during 3DS"; Claude built "cancel it" (abandoned 3DS stuck carts).
- ADR-0016: per-replica fallback, the outage-budget gap the drill found.
- Gifts: recipient from the address book vs one-off address; `clean_text`, `clean_engraving`.
- Shipments: why the tests type the moves again; why no clock in the machine; due time vs now.
- Webhooks, idempotency (ADR-0012), emails, e2e (assert effects, no retries), `safeNextPath`.
- Habit: trade-offs still owed for ADR-0010, ADR-0018 and ADR-0020 (I picked without a reason).
