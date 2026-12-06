# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S2 - Cart and checkout (S1 closed on its checklist; its argon2 exit question
waits for the M0 catch-up review, ADR-0009).
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7), then the M0 catch-up review.

## Last session (2026-12-04/06: #33-#34 merged)
- #33 `carts` + `cart_items`: one open cart per owner (partial unique indexes), exactly-one-owner
  CHECK, `UNIQUE NULLS NOT DISTINCT` lines, 7 constraint tests; `sql` test helper takes bind params.
- #34 + settings: repo is **public**, MIT license, noreply author email (git and GitHub email
  privacy on). About me and How we work moved to `~/.claude/spool-*.md`, imported by CLAUDE.md.
- Ruleset "protect main": PR required, 4 CI checks, squash only, no bypass. Direct push refused.
- ADR-0009: faster pace. Light sessions, store scope cut (see ROADMAP "Deferred until after M2"),
  exit questions deferred to M0.

## Next up
- `orders.cart_id` with its FK (small PR; NOT NULL is possible now that `/buy-now` is cut).
- Then the cart API: guest cart cookie, add/update/remove lines, `GET /cart`, header badge.
- First PR under the ruleset: check the 4 required check names match (a mismatch shows as
  "Expected - waiting"; fix the ruleset, not the workflow).

## In progress / half-done
- (nothing) `main` is clean and green.

## My open `(you)` tasks
- S2: guest-cart merge logic and its tests; `Idempotency-Key` handling on `/pay` and its test.

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Pace and scope: ADR-0009 (light sessions, store cuts, exit questions at M0).

## Open questions and blockers
- AWS CLI has no credentials configured locally (fine until Phase 10).
- `~/.claude/spool-about-me.md` and `spool-how-we-work.md` are outside git: back them up.

## Review queue (for the M0 catch-up review)
- Argon2 vs SHA-256: GPU speed, memory-hard, salt, the "id" hybrid, why 19 MiB (asked twice).
- Test isolation: which two things force re-importing the API client per test?
- Rewrite baked at build time: what concretely breaks?
- `NULLS NOT DISTINCT`: what happens without it on two plain lines of the same product?
- Carts migration: designed and typed by Claude on request; read it and the tests end to end.
- Habit: accepting recommendations without stating the trade-off (12-06: did state it for #33).
