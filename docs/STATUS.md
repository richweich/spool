# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S4 - Gift cards. Buying and spending work end to end; the balance check is in
an open PR.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-30: #86 and #87 merged, #88 open)
- Pay with a gift card (#86, ADR-0023): the quote shows what a code covers, "Place order" reserves
  it with the order, the order's end spends it or gives it back. Stripe's $0.50 minimum handled.
- The code field at checkout (#87); no card form when nothing is left to pay. Checked against the
  Stripe sandbox too.
- `reserve`'s lock is now `FOR NO KEY UPDATE`: `FOR UPDATE` deadlocked with foreign key checks.
- Balance check (#88): page `/gift-cards`, every check rate-limited, table `gift_card_lookups`.

## Next up
- **Merge #88** (CI green, needs my OK; update the branch first, this wrap-up landed after it).
- Then the rest of S4: the worker ends abandoned unpaid orders (they hold gift card money and
  promo uses), the concurrent-redemption drill, admin void, resend a lost gift card email.

## In progress / half-done
- #88 is finished but not on `main`. My local DB already has its migration (`b3d7f1a86c24`), so
  `make up` on `main` fails in `store-api-migrate` until #88 is merged.
- Compose stopped, Docker Desktop running.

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
  the card and not the ledger rows, what the balance was without it, and why the lock is
  `FOR NO KEY UPDATE`.
- `spend` (why it writes two rows). ADR-0023: Claude's pick and reason, I asked which is better.
- Balance check (#88): why right codes count against the limit too.
- Argon2 vs SHA-256; test isolation; `NULLS NOT DISTINCT`; `carts.py` adopt vs merge, savepoint.
- Payments: ADR-0015 (commit between steps, lock twice), ADR-0017 (cancel beats read-then-decide).
- ADR-0018: I agreed "refuse edits during 3DS"; Claude built "cancel it" (abandoned 3DS stuck carts).
- ADR-0016: per-replica fallback, the outage-budget gap the drill found.
- Gifts: recipient from the address book vs one-off address; `clean_text`, `clean_engraving`.
- Shipments: why the tests type the moves again; why no clock in the machine; due time vs now.
- Webhooks, idempotency (ADR-0012), emails, e2e (assert effects, no retries), `safeNextPath`.
- Habit: trade-offs still owed for ADR-0010, ADR-0018 and ADR-0020 (I picked without a reason).
