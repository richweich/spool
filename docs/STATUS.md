# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** S1 - Store skeleton (2 of 9 items done, `store_api` half of the apps item done)
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7)

## Last session (2026-11-19)
- Phase 0 finished (PRs #4, #5): compose `core` profile, README v0, AWS hygiene. Branch
  protection stays deferred to Phase 12.
- PR #6 `apps/store_api` (uv workspace member): FastAPI, async SQLAlchemy, Alembic with an empty
  baseline, `/healthz` + `/readyz` (DB reachable and schema at head), JSON logs, Prometheus
  metrics, non-root image built for amd64/arm64 in CI. Compose profile `store`: postgres,
  idempotent `postgres-init`, `store-api-migrate`, `store-api` (`make up PROFILE=store`, :8000).
- ADR-0002 server-side sessions (Postgres, hashed IDs), ADR-0003 Next.js frontend-only.
- Brand: `docs/brand/` (mark, favicon, color and type tokens; coral is logo-only, fails AA).
- Drill: Postgres stopped under store-api (logged in LEARNING.md).

## Next up
- `apps/web` scaffold: Next.js 16, TS strict, Tailwind + shadcn/ui themed from `docs/brand/`,
  `/api/*` rewrite to store-api, demo-store banner, `web` service in the `store` profile, CI job.
- Then: Mailpit in `store` profile, OpenAPI-generated client, auth.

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
- AWS CLI installed but has no credentials configured locally (fine until Phase 10).

## Review queue
Concepts I got wrong or was shaky on. Claude asks one of these at the start of the next session,
and removes it once I answer it well.
- Readiness fails in Kubernetes: what happens to traffic, and is the container restarted? What
  about liveness? (Answer: removed from Service endpoints, no restart; failing liveness restarts.)
