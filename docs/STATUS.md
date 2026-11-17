# Status

Kept short on purpose: this file is loaded into every Claude Code session. Claude updates it at the
end of each session. History lives in git, not here.

**Current phase:** 0 — Setup
**Next milestone:** M0 — the Spool gift store working end to end with rules-based fraud review
and a simulator (end of Phase S7)

## Last session
- (none yet) Docs added. Nothing built.

## Next up
- Phase 0, first item: create the repo and the `uv` project. Then Part A (storefront, S1).

## In progress / half-done
- (nothing)

## My open `(you)` tasks
- (none yet)

## Decisions made before starting
- Data comes from **Spool**, a fictional gift shop for long-distance couples (keepsakes, voice
  plushies, flowers, distance lamps, e-gift cards) with cart, send-as-a-gift, and gift cards.
  Next.js + FastAPI + Postgres + Stripe sandbox, driven by a simulator. Kaggle dataset and replayer dropped. Build the store first (Part A).
- Batch engine: PySpark (learning goal), over an Iceberg lakehouse. DuckDB only for ad-hoc and CI.
- Lakehouse on AWS later: S3 + Glue + Athena + EMR Serverless. Not Snowflake or Databricks.

## Open questions and blockers
- How comfortable am I with React/TypeScript? Decides how much frontend I write vs review.

## Review queue
Concepts I got wrong or was shaky on. Claude asks one of these at the start of the next session,
and removes it once I answer it well.
- (empty)
