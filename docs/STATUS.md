# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S1 - Store skeleton (5 of 11 items done; auth item: 3 of 5 PRs merged)
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7)

## Last session (2026-11-28, long)
- #15 Mailpit in `store` profile (:8025). #16 typed API client: `make api-client` exports
  FastAPI's schema to `apps/store_api/openapi.json` and generates `apps/web/src/lib/api/schema.d.ts`;
  stale files fail tests/CI. Probes hidden from the schema.
- #17 auth PR 1: `users` + `sessions`, argon2id (OWASP params), signup/login/logout/me, session
  cookie per ADR-0002, models-vs-migrations test.
- #18 auth PR 2: CSRF synchronizer token + Fetch-Metadata check, app-wide (ADR-0004).
- #19 auth PR 3a: Redis, rate limits (email / IP / signup), fail open, Redis not in readiness
  (ADR-0005). Locally the per-IP limit is spoofable (Next fills XFF only when absent).
- Mac toolchain: Node 26.13.1, pnpm 12.23.0, uv 0.13.9 (pinned in brew; bump via PR, re-pin).

## Next up
- Auth PR 3b: `devices` (device-ID cookie) + `login_events` (user, device, IP, success, time).
- Auth PR 4: signup/login pages, header "signed in as", **first web tests (Vitest)**: PR 2's
  client bug (no token on logout) showed the gap.
- Then: 422 errors in the store format; catalog; my `orders` migration.

## In progress / half-done
- (nothing) `main` is clean and green.

## My open `(you)` tasks
- S1: `orders` table migration and SQLAlchemy model, by hand (after auth; needs `users`).

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.
- Notebooks only for EDA; everything a later step depends on lives in the package with tests.

## Open questions and blockers
- AWS CLI has no credentials configured locally (fine until Phase 10).

## Review queue
- Probes: readiness fails in k8s, what happens? Liveness? (I mixed them up on 11-25: readiness =
  no traffic, no restart; liveness = restart.)
- Rewrite baked at build time: what concretely breaks? (`localhost` = the web container itself;
  one build per environment, so the tested image isn't the deployed one.)
- Habit: I keep skipping the "what if we didn't have it?" half. Answer it every time.
