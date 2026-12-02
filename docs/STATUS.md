# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S1 - Store skeleton: **checklist complete**; exit check has 1 question left
(argon2), then S2 - Cart and checkout.
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7)

## Last session (2026-12-01/02, very long: #23-#31 merged)
- Auth done: #24 signup/login pages, header, `GET /api/auth/session` (always 200); #25 every
  error in the store format, 422 no longer echoes the password.
- #26 `orders` table: money invariants as CHECKs (design mine, code typed by Claude on request).
- #27 ESLint enforces ADR-0003. #28 CI builds arm64 only on main (ADR-0007; web image ~2 min).
- #29 web JSON logs and metrics on :9464 from Next.js OTel spans (ADR-0008); deprecated
  `prom-client` and `sdk-trace-node` replaced by `@prometheus-io/client` and `@opentelemetry/sdk-trace`.
- #30 catalog API: `products`, `store-api-seed` (26 products), `/categories`, `/products`.
- #31 catalog pages under cacheComponents (data in `<Suspense>`; soft 404 for unknown slugs).

## Next up
- Start of session: answer the argon2 exit question; if it holds up, S1 is done.
- Then S2 concept briefing (payment intents, auth vs capture, webhooks, idempotency keys).

## In progress / half-done
- (nothing) `main` is clean and green.

## My open `(you)` tasks
- S2: write the `carts` migration myself (the `orders` one I designed but didn't type).

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Notebooks for EDA and first model experiments; what later steps depend on moves into the
  package with tests (Phase 1 has both notebooks on the roadmap).

## Open questions and blockers
- AWS CLI has no credentials configured locally (fine until Phase 10).
- pnpm warns that `eslint-config-next`'s plugins don't list ESLint 10 as a peer (upstream; lint works).

## Review queue
- Argon2 vs SHA-256 (12-02: I only said "SHA-256 is fast". Need: GPU billions/s, memory-hard,
  salt, the "id" hybrid, why 19 MiB and not the default 64 MiB).
- Test isolation, concretely: which two things force re-importing the API client per test?
  (`fetch` captured at `createClient`, now fixed by looking it up per call; the token cache.)
- Rewrite baked at build time: what concretely breaks? (`localhost` = the web container itself;
  one build per environment, so the tested image isn't the deployed one.)
- Habit: I accept recommendations without stating the trade-off (ADR-0007, -0008). Say it first.
- Habit: I keep skipping the "what if we didn't have it?" half (again 12-02: metrics port).
