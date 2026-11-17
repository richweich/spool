# PayGuard — Architecture

> **Data source update (read first).** PayGuard now protects a real storefront, **Spool** (a long-distance gift shop), and
> gets all its data from it. `docs/STOREFRONT.md` is the source of truth for the store, the
> simulator, the checkout/decision flow, and event schemas. Where this file disagrees with it:
>
> | This file says | Now means |
> |---|---|
> | Kaggle dataset, bootstrap/live windows | Simulator **backfill** history (training) and **live mode** traffic |
> | replayer | simulator (`apps/simulator`), driving the store's public API |
> | `transactions.raw` | `store.events` (from the store's outbox) |
> | scorer consuming Kafka | **decision service** called synchronously by the store (`POST /decide`); still logs every decision and publishes `transactions.scored` |
> | `api` + `ui` (analyst console) | Admin area of the Next.js app and the store API |
> | per-card features only | velocity per card, device, IP, user, and shipping address; gift card activity (STOREFRONT.md §7) |
> | drift scenarios on transactions | simulator persona scenarios (STOREFRONT.md §5) |
>
> Everything else here (simulated time, lakehouse, Spark, labels and maturity, model lifecycle,
> monitoring, infrastructure) still applies.

## Summary
A **replayer** streams historical card transactions into Kafka as if they were live, and can inject
controlled drift. A **feature processor** keeps per-card and per-merchant features fresh in Redis.
The **scorer** loads the `@champion` model from the MLflow registry, scores each transaction, logs
the exact features it used, and publishes the result. Flagged transactions land in an **analyst
console**. Chargeback labels arrive **days later** in simulated time, get joined to predictions,
and feed **monitoring** and **Airflow** retraining. Batch work (point-in-time features, training
sets, backfills) runs as **PySpark** jobs over an **Iceberg lakehouse**. A retrained model must
pass a **validation gate**, run in **shadow**, and only then be promoted. Runs on Docker Compose,
then kind, then AWS (EKS for services; S3, Glue, Athena and EMR Serverless for the lakehouse).

## Lakehouse
Iceberg tables in the object store, with a catalog that tracks them. Spark is the engine that
writes them.

| Namespace | Contents | Written by |
|---|---|---|
| `raw` | Downloaded transactions as-is; daily exports of the Postgres prediction log, labels, decisions | Ingest job; Airflow export task |
| `staging` | Cleaned, typed, card IDs hashed, PII dropped, deduplicated | Spark |
| `features` | Point-in-time offline features per transaction | Spark |
| `training` | Labeled, matured training sets for a window. Each run records the snapshot ID in MLflow | Spark |
| `analytics` | Daily fraud rate, model performance by slice, drift history | Spark (or SQL in Athena) |

| | Local | AWS |
|---|---|---|
| Storage | SeaweedFS (S3 API) | S3 |
| Catalog | Lakekeeper (Iceberg REST catalog) | AWS Glue Data Catalog |
| Batch engine | PySpark, local mode in Docker | EMR Serverless (pay per run) |
| Ad-hoc SQL | DuckDB | Athena |

Postgres stays the operational database for the live system. Airflow copies each simulated day of
the prediction log into `raw` so batch jobs never read Postgres directly.

## Data flow

```
                        ┌────────────────────┐
  Parquet dataset ────► │ replayer           │── drift scenarios (YAML)
  (live window)         └───┬────────────┬───┘
                            │            │ sim.clock (one tick per simulated day)
           transactions.raw │            └──────────────────────────────┐
                            ▼                                           │
                  ┌────────────────────┐     ┌───────────┐              │
     invalid ◄────│ feature-processor  │───► │  Redis    │              │
  transactions.dlq└─────────┬──────────┘     └─────┬─────┘              │
                            │                      │ online features    │
                            ▼                      ▼                    │
                  ┌────────────────────────────────────┐  loads @champion
                  │ scorer (FastAPI + Kafka consumer)  │◄─ (+ @challenger in shadow)
                  └─────────┬──────────────────────────┘        ▲       │
          transactions.scored (score + features used)           │       │
               ┌────────────┴───────────┐                 ┌─────┴─────┐ │
               ▼                        ▼                 │  MLflow   │ │
      ┌────────────────┐       ┌─────────────────┐        │ tracking +│ │
      │ Postgres       │◄──────│ api (UI backend) │◄─ UI  │ registry  │ │
      │ prediction log │       └─────────────────┘        └─────▲─────┘ │
      │ labels, reviews│◄── labels.chargebacks (delayed)        │       │
      └───────┬────────┘◄── analyst.decisions                   │       ▼
              │                                        ┌────────┴──────────────┐
              ▼                                        │ Airflow               │
   ┌──────────────────────┐   metrics, reports         │ label_join            │
   │ Prometheus / Grafana │ ◄───────────────────────── │ drift_check ─► retrain│
   │ Evidently reports    │                            │ train → gate → register│
   └──────────────────────┘                            └───────────────────────┘
```

## Simulated time (read this before writing any pipeline code)
The replay runs much faster than real time (default **1 simulated day per minute**). Wall-clock
time is therefore meaningless for anything about the data.

- Every message carries `event_time`. Windows, label delays, and drift periods use it.
- The replayer publishes a tick to `sim.clock` at each simulated day boundary and keeps the
  current sim time in Postgres (`sim_clock` table) and as a Prometheus gauge.
- Airflow DAGs are **not** on wall-clock cron. They are triggered by sim-clock ticks and receive
  `window_start` / `window_end` in simulated time as parameters. Tasks never call `now()`.
  How the tick reaches Airflow is an ADR: (a) a small bridge that calls the Airflow REST API, or
  (b) Airflow 3 event-driven scheduling watching the `sim.clock` topic.
- **Two kinds of charts.** System metrics (latency, errors, consumer lag) are wall-clock and live
  in Prometheus. ML metrics over time (drift, precision, flag rate per simulated day) are written
  to Postgres with sim timestamps and charted in Grafana from the Postgres data source.
- Pausing the replayer pauses the world. That's what makes drills repeatable.

## Data
- **Dataset:** Kaggle "Credit Card Transactions Fraud Detection Dataset" (made with the Sparkov
  simulator). About 1.85M transactions over 2019–2020, roughly 0.5% fraud; confirm both in EDA.
  At 1 sim-day per minute that is around 40 messages per second.
- **Two windows:**
  - *Bootstrap window* (2019): the "history" the first model is trained on. Split by time into
    train / validation / test.
  - *Live window* (2020): never seen in training. This is what the replayer streams.
- **Known limitation, say it in interviews:** the data is synthetic and the fraud patterns are
  simple, so offline metrics will look better than any real fraud model. The project's value is the
  system around the model. The drift scenarios are what make the model's job hard.
- **PII:** names and card numbers are fake but handled as real. Card numbers are hashed at
  ingestion; names and street addresses are dropped.
- Generating new data with the Sparkov generator (custom fraud profiles) is the route to real
  concept drift beyond the built-in scenarios.
- Data lives in `data/` (gitignored) and the object store, never in git.

### Drift scenarios (`scenarios/*.yaml`, applied by the replayer)
| Scenario | What changes | Type | Right response |
|---|---|---|---|
| `amount_inflation` | Legit amounts rise X% | Covariate drift | Usually none; watch performance |
| `merchant_mix_shift` | Category proportions change | Covariate drift | Watch; retrain if performance drops |
| `new_fraud_ring` | Fraud appears where the model rarely saw it | Concept drift | Retrain |
| `schema_break` | A field goes null or changes type | Data quality bug | Fix the data. Do **not** retrain |

The last column matters: drift detected does not always mean retrain.

## Message contracts
- JSON messages validated by pydantic models in `src/payguard/common/schemas.py`, each with a
  `schema_version`. Partition key is the hashed card ID so one card's events stay in order.
- Messages that fail validation go to `transactions.dlq` with the error attached, and a counter
  metric increments.
- Stretch: Avro or Protobuf with a schema registry, to learn schema evolution rules.

## Components

| Component | Tech | Responsibility |
|---|---|---|
| replayer | Python, confluent-kafka | Publishes the live window in event-time order at a set speed. Applies drift scenarios. Emits delayed chargeback labels and sim-clock ticks. Can pause, resume, and jump. |
| feature-processor | Python consumer | Validates messages, updates rolling features in Redis using the shared feature code. |
| scorer | FastAPI, LightGBM, MLflow client | `POST /score` and Kafka consumer mode. Reads features from Redis with a timeout and a documented fallback when they're missing. Logs score, decision, model version, latency, **and the feature vector used**. Picks up a new `@champion` without a redeploy (poll the alias and swap). Runs `@challenger` in shadow. |
| api | FastAPI | UI backend: review queue, transaction detail with reasons, decisions, model and drift status. |
| ui | React + Vite + TypeScript | Analyst console and model-health page. Not a learning target; Claude writes nearly all of it. Fallback: Streamlit. |
| postgres | Postgres | Prediction log, labels, decisions, ML metrics by sim time, sim clock; MLflow and Airflow metadata. |
| redis | Redis | Online feature store. |
| objectstore | SeaweedFS locally → S3 on AWS | Iceberg tables, MLflow artifacts, Evidently reports. Code only ever talks to the S3 API. |
| iceberg-catalog | Lakekeeper (Iceberg REST) → AWS Glue | Which tables exist, their schemas and snapshots. |
| spark | PySpark (local mode) → EMR Serverless | Ingest, staging, offline features, training sets, backfills, analytics tables. Launched by Airflow. |
| duckdb | DuckDB (library, no server) | Quick queries on Iceberg tables in notebooks; fast CI tests on samples. |
| mlflow | MLflow 3.x | Experiment tracking and model registry with aliases. |
| airflow | Airflow 3.x, LocalExecutor | `label_join`, `train_model`, `drift_check`, `retrain_on_drift`. I use Airflow 2-style DAGs at work; note what 3.x changes as we go. |
| monitoring | Evidently, Prometheus, Grafana, Alertmanager | Drift, delayed-label performance, system metrics, alerts to a human. |
| CI/CD | GitHub Actions, GHCR then ECR | Lint, types, tests, image build and scan, model CI. |
| k8s | kind → EKS, Helm, Argo CD | Deployments, autoscaling, GitOps. Strimzi for Kafka, CloudNativePG for Postgres, KEDA for scaling consumers on lag, kube-prometheus-stack. |
| IaC | Terraform | VPC, EKS, ECR, S3, Glue databases, EMR Serverless app, Athena workgroup, IAM with a GitHub OIDC role, budget alarm. Remote state in S3 with native locking. |

## Features: one spec, two engines
- `features/spec.py` declares each feature once: name, entity (card or merchant), window,
  aggregation, default when history is missing.
- **Offline** (training): PySpark over `staging`, written to `features`. Point-in-time correct: a
  rolling "transactions in the last 24h" for a row only counts events strictly before that row's
  `event_time` (window functions with `rangeBetween` over event time, partitioned by card).
- **Online** (serving): the Python feature processor maintains the same values in Redis.
- Two implementations of the same logic is how real companies get training/serving skew. That's
  the trade-off for using Spark offline, and it's deliberate here.
- **Parity test:** run a sample of events through both paths and assert values match within a
  tolerance. Runs in CI. If it fails, the build fails.
- **Feature logging:** the scorer stores the feature vector with every prediction. Later
  retraining can train on exactly what the model saw (ADR: logged features vs offline recompute).

## Labels
- A fraud label arrives on `labels.chargebacks` some simulated days after the transaction.
- A transaction counts as **legit** only once the **maturity window** has passed with no
  chargeback. Training and performance metrics use matured transactions only. Using fresher data
  silently labels undiscovered fraud as legit.
- Analyst decisions are early labels, but only for flagged transactions, so they're biased toward
  what the current model already suspects.
- PayGuard flags for review and never blocks, so every transaction eventually gets a true label.
  A real system that declines payments never learns the truth about those; know this gap.

## Model lifecycle
1. **Train** (`train_model`): Spark builds the matured, labeled training set for the window into
   `training` (snapshot ID recorded) → validate (Pandera on a sample, row-count and null checks in
   Spark) → time-based split → LightGBM and a logistic-regression baseline on the pandas/Arrow
   result → tune (Optuna) → calibrate → choose the threshold by expected cost. Spark prepares the
   data; model training runs in Python because the data fits in memory, which is normal.
2. **Gate:** challenger and champion are scored on the *same* recent holdout. The challenger must
   hold PR-AUC within tolerance, keep recall at the fixed review budget, show no large regression
   on slices (category, amount bucket, new vs known card), stay calibrated (Brier), and meet the
   latency budget. The gate writes a report to MLflow whether it passes or fails.
3. **Register:** model version with metrics, data window, git SHA, schema, and model card. Alias
   `@challenger`.
4. **Shadow:** the scorer runs the challenger beside the champion. Its scores are logged, not used.
5. **Promote:** move `@champion` (manual approval first, automated later). The scorer swaps models
   on its next alias poll. **Rollback** is moving the alias back.

## Monitoring and what it triggers
| Signal | Where | Available | Action |
|---|---|---|---|
| Latency, errors, consumer lag, DLQ rate | Prometheus | Immediately | Alert a human |
| Schema / validation failures | Pandera, DLQ | Immediately | Alert; fix data; never retrain |
| Feature drift (PSI, KS, Jensen-Shannon) | Evidently in `drift_check` | Immediately | Record; alert past threshold |
| Prediction drift (score distribution, flag rate) | `drift_check` | Immediately | Early warning; alert |
| Precision, recall, PR-AUC on matured labels | `label_join` | After the maturity window | The ground truth; triggers retrain |

`drift_check` is the decision point. It runs each simulated day, writes metrics, and triggers
`retrain_on_drift` itself when the retrain policy is met (performance drop on matured labels, or
sustained drift on important features). Alertmanager is for telling a human, not for driving
pipelines.

## Local resource plan (24 GB Mac)
Compose profiles so the whole stack is never forced to run at once:
`core` (postgres, objectstore, iceberg-catalog, mlflow) · `stream` (kafka, redis, replayer,
feature-processor, scorer, api, ui) · `pipelines` (airflow, spark) · `monitoring` (prometheus,
grafana). Spark runs with a memory cap (start with 4 GB for the driver) and only during jobs.
On kind, run one node and keep Airflow outside the cluster unless there's a reason (ADR).

## Repo layout
```
payguard/
├── CLAUDE.md
├── README.md                 # kept current from Phase 0, not written at the end
├── Makefile
├── pyproject.toml
├── .claude/                  # settings.json, skills/session-start, skills/session-end
├── docs/
│   ├── STATUS.md  ROADMAP.md  ARCHITECTURE.md  LEARNING.md
│   ├── adr/
│   ├── model-card.md
│   └── runbook.md
├── data/                     # gitignored
├── notebooks/                # EDA only
├── src/payguard/
│   ├── common/               # settings, logging, schemas, sim clock helpers
│   ├── data/                 # download, validate, split
│   ├── features/             # spec.py, offline/ (PySpark), online/ (Python)
│   ├── jobs/                 # PySpark entry points: ingest, staging, features, training_set, backfill, analytics
│   ├── training/             # train, tune, evaluate, gate, register
│   ├── serving/              # scorer app and consumer
│   ├── streaming/            # replayer, feature_processor
│   ├── api/                  # UI backend
│   └── monitoring/           # drift jobs, metric writers
├── ui/
├── pipelines/airflow/dags/
├── scenarios/
├── infra/
│   ├── compose/  docker/  k8s-by-hand/  helm/payguard/  argocd/
│   └── terraform/            # modules: network, eks, ecr, s3, iam, budget
├── tests/
└── .github/workflows/
```

## Decisions to record as ADRs
- PySpark as the batch engine even though the data fits on one machine: learning goal and match
  with industry pipelines; DuckDB kept for ad-hoc queries and CI. Know where the crossover is.
- Iceberg on AWS (S3 + Glue + Athena + EMR Serverless) instead of Snowflake or Databricks: one
  cloud, lowest cost, open format that both of those can read.
- Kafka self-run (Compose, then Strimzi) instead of MSK: cost.
- LightGBM instead of deep learning: tabular data, fast, explainable; the norm for fraud.
- Local S3-compatible store: which one, and why not MinIO.
- MLflow aliases instead of the old registry stages.
- Pandera instead of Great Expectations (know both).
- How the scorer gets a new model: baked into the image, loaded at startup, or polled and swapped.
- Training data: logged features or offline recompute.
- How sim-clock ticks trigger DAGs.
- Retrain policy: which signals, which thresholds, what stays manual.
- Redis first, Feast later.
- GitHub Actions instead of GitLab CI: public portfolio.
- In-cluster Postgres instead of RDS: cost.

## Known simplifications
Single Kafka broker, no auth between services locally, synthetic data, simulated label delay, one
region, no real on-call. Each is fine for a portfolio as long as I can say what production would
do instead.
