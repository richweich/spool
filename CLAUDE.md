# PayGuard — Claude Code project guide

PayGuard is a portfolio MLOps project: a **real-time payment fraud detection platform**
protecting **Spool**, a gift shop for long-distance couples (Next.js + FastAPI +
Postgres + Stripe sandbox)
driven by a traffic simulator. The goal is a production-style ML system I can demo,
put on my resume, and **defend in interviews** for MLOps / ML platform / ML engineer roles.
Learning is the point. A working system I can't explain is a failure.

Current state, loaded every session:
@docs/STATUS.md

Read on demand (don't load all of these every session):
- `docs/ROADMAP.md` — phases, checklists, milestones. Source of truth for what's next.
- `docs/STOREFRONT.md` — the Spool store (cart, gifting, gift cards): stack, checkout and risk flow, data model, APIs,
  events, simulator. Source of truth for anything store-related, and for where data comes from.
- `docs/ARCHITECTURE.md` — ML platform: simulated time, lakehouse, features, labels, model
  lifecycle, monitoring, repo layout.
- `docs/LEARNING.md` — concept tracker, exit questions per phase, drill log, interview bank.
- `docs/adr/` — decision records.

Personal context and how we work together (background, coaching rules) live outside the repo:
@~/.claude/spool-about-me.md
@~/.claude/spool-how-we-work.md

## Engineering rules
- Python 3.12 with **uv**; **ruff**, **mypy**, **pytest**, `pre-commit`. Common tasks in the
  `Makefile`. Pin every dependency and image version; commit lockfiles.
- **Check current docs before writing against fast-moving tools.** Airflow 3.x, MLflow 3.x,
  Evidently (new API since 0.7), Feast, Strimzi, Argo CD, and the EKS Terraform modules have all
  changed a lot; don't write them from memory. Read the docs for the pinned version first.
- **Images:** official upstream images only (`apache/kafka`, `postgres`, `redis`, …). No Bitnami
  images or charts (the free catalog was retired) and no MinIO (community edition is archived).
- **Features: one spec, two engines.** `src/payguard/features/spec.py` defines each feature once
  (name, entity, window, default). Offline features are computed in PySpark
  (`features/offline/`), online features in Python (`features/online/`), both generated from the
  spec. The offline/online **parity test** is the guard against skew and must stay green.
- **Spark rules.** Version pinned in an ADR; local mode in Docker with a memory cap. Jobs are
  idempotent: they rewrite whole partitions or use `MERGE INTO` on Iceberg tables. Prefer built-in
  functions over Python UDFs (and say why). Unit-test transformations on small DataFrames. For each
  new job, look at `explain()` and the Spark UI with me before calling it done.
- **Lakehouse.** Iceberg tables in the object store (S3 on AWS): `raw` → `staging` → `features` →
  `training` → `analytics`. Spark writes them; DuckDB is only for quick queries and fast CI tests.
  Each training run records the Iceberg snapshot ID it read, in MLflow.
- **Simulated time, never wall clock.** The replay runs faster than real time. Anything about the
  data (windows, label delay, drift periods, DAG ranges) uses event time from the stream or the
  sim clock. No `datetime.now()` in data logic. See ARCHITECTURE.md → Simulated time.
- **Time-based splits only.** No random splits on transaction data. Features must be
  point-in-time correct (only use what was known at the transaction's event time).
- **Idempotent by default.** Consumers and DAG tasks must be safe to retry and re-run.
- **Message contracts** are pydantic models with a `schema_version`: events in
  `src/payguard/common/schemas.py`, the `/decide` request and response in `common/risk.py`. Invalid messages go to the dead-letter topic, not into the void.
- Card numbers and names in the dataset are synthetic, but treat them as real: hash card IDs, keep
  PII out of logs, features, and MLflow artifacts.
- Config through environment variables and pydantic-settings. No hardcoded hosts or credentials.
- Every service: multi-stage non-root Dockerfile, health and readiness endpoints, structured JSON
  logs, Prometheus metrics. Images build for linux/arm64 and linux/amd64.
- **RAM budget.** Compose uses profiles (`core`, `stream`, `pipelines`, `monitoring`); start only
  what the task needs. Airflow runs with LocalExecutor.
- Tests: unit tests for features and validation; one integration test per service; the
  offline/online feature parity test must stay green.
- Local first: everything runs on `docker compose`, then `kind`, before AWS.

## Safety and cost
`.claude/settings.json` makes Claude Code ask before `terraform`, `aws`, `eksctl`, force-push and
`git reset --hard` commands, and it can't read `.env`. The rules below apply either way.
- Commits, pushes to a branch, PRs and squash-merging my own PRs once CI is green: no need to ask.
- Never commit secrets. `.env` is gitignored. CI reaches AWS through GitHub OIDC, never stored keys.
- **Stripe: sandbox keys only** (`sk_test_`/`pk_test_`). Refuse to use a live key. Card data must
  never touch our servers or logs; only Stripe's Payment Element handles it.
- Never use the AWS root user.
- Before anything that creates billable AWS resources: tell me what it creates and a rough hourly
  cost, then wait for my yes.
- Every AWS session ends with `terraform destroy` unless I say otherwise. Remind me, then verify
  nothing is left running.
- No force-push or `reset --hard` without asking.

## Quick reference
- Topics: `store.events`, `store.events.dlq`, `store.blocklist` (compacted),
  `store.blocklist.dlq`, `transactions.scored`, `labels.chargebacks`, `sim.clock`
- Store: `apps/web` (Next.js, pnpm), `apps/store_api` (FastAPI + worker), `apps/simulator`.
  Next.js is frontend-only; all business logic lives in the FastAPI backend.
- MLflow model `payguard-fraud`; aliases `@champion` (serving) and `@challenger` (shadow)
- Iceberg namespaces: `raw`, `staging`, `features`, `training`, `analytics`
- Services: `web`, `store-api`, `store-worker`, `store-relay`, `simulator`, `decision-service`,
  `blocklist-sync`,
  `feature-processor`, `airflow`, `spark`,
  `iceberg-catalog`, `mlflow`, `postgres`, `redis`, `kafka`, `objectstore`, `prometheus`, `grafana`
