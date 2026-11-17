# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** 0 - Setup (5 of 10 items done)
**Next milestone:** M0 - the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7)

## Last session (2026-11-17)
- PR #1: `uv` project `payguard` (Python 3.12, src layout), ruff + mypy strict + pytest,
  pre-commit (ruff/mypy run from `uv.lock`), Makefile (`make check`), GitHub Actions CI running
  `make check` on every PR. Actions pinned by SHA.
- PR #2: ADR-0001 pins the stack. Spark 4.1.4 (Iceberg 1.12 stops at 4.1), Iceberg 1.12.0,
  Lakekeeper 0.15.1, SeaweedFS 4.54, Postgres 18.7 (shared, a DB per service), Airflow 3.4.0,
  MLflow 3.18.0.
- Repo stays private and named `spool`. Branch protection needs public or Pro: deferred to
  Phase 12. Until then, never merge on red.

## Next up
- Phase 0: Compose with profiles, `core` profile = Postgres, SeaweedFS, Lakekeeper, MLflow, using
  the versions in ADR-0001. Done when `make up` opens the MLflow UI.
- Then: Spark container writing/reading a test Iceberg table (check the Python version inside the
  Spark image), AWS account hygiene, README v0.

## In progress / half-done
- (nothing) `main` is clean and green.

## My open `(you)` tasks
- (none)

## Standing decisions
- Data comes from **Spool**, our own store + simulator (no Kaggle). Build the store first (Part A).
- Batch engine PySpark over Iceberg; DuckDB only ad hoc/CI. AWS later: S3 + Glue + Athena + EMR
  Serverless. Versions: ADR-0001.

## Open questions and blockers
- How comfortable am I with React/TypeScript? Decides how much frontend I write vs review.
- AWS CLI not installed yet; needed for the AWS hygiene item.

## Review queue
Concepts I got wrong or was shaky on. Claude asks one of these at the start of the next session,
and removes it once I answer it well.
- Lockfile: why do we still need `uv.lock` when direct deps are pinned exactly? (Answer:
  transitive dependencies.)
- Before upgrading Spark, what three things do we check? (Iceberg runtime for that minor,
  PySpark bumped in the same PR, EMR Serverless support.)
