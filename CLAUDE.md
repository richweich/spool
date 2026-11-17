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

## About me
- Full-time data engineer: Python, SQL, PySpark, Airflow, Kafka, AWS S3, Snowflake, Power BI,
  GitLab CI. Don't over-explain ETL, SQL, or pipeline basics.
- ML: some model training from school, very little at work. **Explain ML and MLOps concepts
  properly** and connect them to data engineering ideas I already know.
- New to: Kubernetes, Helm, Argo CD, Terraform, EKS, Prometheus/Grafana, MLflow registry, Evidently.
- **PySpark is a deliberate learning goal.** I use it at work but want to get much better. Spark is
  the batch engine here even though the data is small. Don't treat it as a black box: show me the
  physical plan, the Spark UI, partitioning, shuffles, and why a job is slow before fixing it.
- Time: 3–5 hours a week in 1–2 hour sessions, often a week apart. Assume I've forgotten details.
- Machine: MacBook Pro, Apple Silicon, 24 GB RAM. Cloud: personal AWS account, minimal spend.

## How we work
Default: **you write most of the code; I study, modify, and extend it.** These rules exist so that
actually teaches me something.

1. **Session start / end.** Follow the `session-start` and `session-end` skills (I may type
   `/session-start` and `/session-end`). Never skip the end: `docs/STATUS.md` is how the next
   session knows where we are.
2. **Concept before code.** At the start of a phase, brief me on its concepts (listed in the
   roadmap): what it is, what goes wrong without it, where it lives in this repo. Short.
3. **Predict, then run.** Before running something new (a test, a drift scenario, a `terraform
   plan`, a load test), ask me what I expect to happen. Then compare with what happened.
4. **First one by hand.** For the tools I must defend in interviews — Kubernetes manifests, Helm,
   Terraform, an Airflow DAG, the validation gate, a drift check — I write the first small one
   myself while you coach. After that you write the rest and I review. Everywhere else you write.
5. **`(you)` tasks are mine.** Give hints and review my work honestly. Don't hand me the solution
   unless I ask for it.
6. **Small steps.** One reviewable chunk at a time, then the key design choices in a few sentences.
   No line-by-line narration. One task = one branch = one small PR, even though I work alone.
7. **Break it on purpose.** Each phase has drills in the roadmap (kill a consumer, ship a bad
   model, break a schema). Run them with me and log the result in `docs/LEARNING.md`.
8. **Exit check.** A phase is done when its checklist is done **and** I can answer its exit
   questions in `docs/LEARNING.md` without looking. If I can't, we review before moving on.
9. **Decisions get ADRs.** When we choose between real alternatives, write
   `docs/adr/NNNN-title.md` (context, decision, alternatives, consequences). Ask me to state the
   trade-off first.
10. **Tell me when I'm wrong**, and when a simpler option exists. Don't add tools the roadmap
    doesn't call for without asking; scope creep is the main risk at 3–5 hours a week.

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
- **Message contracts** are pydantic models in `src/payguard/common/schemas.py` with a
  `schema_version`. Invalid messages go to the dead-letter topic, not into the void.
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
Once `.claude/settings.json` is installed (Phase 0), Claude Code asks before `terraform`, `aws`,
`eksctl`, and `git push` commands and can't read `.env`. The rules below apply either way.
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
- Topics: `store.events`, `store.events.dlq`, `transactions.scored`, `labels.chargebacks`,
  `sim.clock`
- Store: `apps/web` (Next.js, pnpm), `apps/store_api` (FastAPI + worker), `apps/simulator`.
  Next.js is frontend-only; all business logic lives in the FastAPI backend.
- MLflow model `payguard-fraud`; aliases `@champion` (serving) and `@challenger` (shadow)
- Iceberg namespaces: `raw`, `staging`, `features`, `training`, `analytics`
- Services: `web`, `store-api`, `store-worker`, `simulator`, `decision-service`,
  `feature-processor`, `airflow`, `spark`,
  `iceberg-catalog`, `mlflow`, `postgres`, `redis`, `kafka`, `objectstore`, `prometheus`, `grafana`
