# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S1 - Store skeleton (3 of 11 items done; both apps exist, Mailpit missing)
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7)

## Last session (2026-11-23)
- PR #10: wrap-up of 2026-11-19 (it had been cut short).
- PR #11 `apps/web`: Next.js 16, TS strict, Tailwind 4, shadcn/ui (radix) themed from
  `docs/brand/`, demo banner, hero, footer API status. `src/proxy.ts` forwards `/api/*` to
  `STORE_API_URL` at runtime (rewrites are frozen at build; ADR-0003 amended). store-api public
  routes now under `/api` (`GET /api/version`). `web` in the `store` profile on :3000.
  CI: `web` job + multi-arch image matrix. `make check` = `py-check` + `web-check`.
- PR #13: uv bumped to 0.13.9 after `brew upgrade` broke the exact pin; `brew pin uv` on the Mac.
  To upgrade uv: unpin, upgrade, bump pyproject + store-api Dockerfile + ADR-0001 in a PR, re-pin.
- Mac toolchain: Node 26.13.1, pnpm 12.23.0 (global via `npm i -g`), uv 0.13.9 (pinned in brew).

## Next up
- Mailpit in the `store` profile (ticks the apps item).
- Typed client generated from FastAPI's OpenAPI (`openapi-typescript` + `openapi-fetch`), with a
  CI check that it isn't stale.
- Then auth (signup, login, sessions per ADR-0002, CSRF, rate limit).

## In progress / half-done
- (nothing) `main` is clean and green.

## My open `(you)` tasks
- S1: `orders` table migration and SQLAlchemy model, by hand (after auth).

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Build the store first (Part A).
- Batch engine PySpark over Iceberg; DuckDB only ad hoc/CI. AWS later: S3 + Glue + Athena + EMR
  Serverless. Versions: ADR-0001.
- Frontend: I read React/TS reasonably; Claude writes `apps/web`, I review.

## Open questions and blockers
- AWS CLI has no credentials configured locally (fine until Phase 10).

## Review queue
- Probes: readiness fails in k8s, what happens (no traffic, no restart)? Liveness fails? And why
  must web's readiness NOT check store-api? (Cascading outage; readiness = what *this* service
  needs.)
- Rewrite baked at build time: what concretely breaks? (`localhost` = the web container itself;
  one build per environment, so the tested image isn't the deployed one.)
