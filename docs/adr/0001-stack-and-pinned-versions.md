# ADR-0001: Stack and pinned versions

- **Status:** Accepted
- **Date:** 2026-11-17
- **Phase:** 0 - Setup

## Context
Phase 0 starts the local platform (Compose `core` profile, then a Spark container that writes an
Iceberg table). Before pulling any image we need to fix which tools and which exact versions we
run, because:

- Unpinned images (`latest`) change under us; a rebuild months later gives a different system.
- The lakehouse pieces have to agree with each other. Iceberg ships a separate Spark connector
  jar per Spark minor version, and only for the Spark versions it supports.
- Everything must run on Apple Silicon (arm64) locally and on amd64 in CI and AWS.
- Project rules: official upstream images only, no Bitnami, no MinIO.

## Decision

| Component | Choice | Pinned version | Image / artifact |
|---|---|---|---|
| Python | CPython | 3.12 | `.python-version`, `requires-python = ">=3.12,<3.13"` |
| Package manager | uv | 0.13.9 | `[tool.uv] required-version` |
| Batch engine | Apache Spark (local mode) | 4.1.4, Java 21 | `apache/spark:4.1.4-java21-python3` |
| Spark client | PySpark | 4.1.4 | must equal the Spark version |
| Table format | Apache Iceberg | 1.12.0 | `org.apache.iceberg:iceberg-spark-runtime-4.1_2.13:1.12.0` |
| Iceberg catalog (local) | Lakekeeper (Iceberg REST) | 0.15.1 | `quay.io/lakekeeper/catalog:v0.15.1` |
| Iceberg catalog (AWS) | AWS Glue Data Catalog | managed | - |
| Object store (local) | SeaweedFS, S3 API | 4.54 | `chrislusf/seaweedfs:4.54` |
| Object store (AWS) | Amazon S3 | managed | - |
| Operational DB | PostgreSQL | 18.7 | `postgres:18.7-bookworm` |
| Event streaming | Apache Kafka, KRaft (added 2026-12-31, S5) | 4.4.0 | `apache/kafka:4.4.0` |
| Orchestrator | Apache Airflow, LocalExecutor | 3.4.0 | `apache/airflow:3.4.0-python3.12` |
| Experiment tracking / registry | MLflow | 3.18.0 | `ghcr.io/mlflow/mlflow:v3.18.0` |

All images above publish both `linux/arm64` and `linux/amd64` (checked with
`docker manifest inspect` on 2026-11-17).

Postgres is shared: separate databases for Lakekeeper, MLflow, Airflow and the store (`store`),
one server. Application code reaches the object store and catalog only through endpoint URLs in
environment variables, so local and AWS differ in config, not code.

### Why these versions
- **Spark 4.1.4, not the newest 4.3.0.** Iceberg 1.12.0 (newest) publishes Spark runtimes only up
  to Spark 4.1 and builds against 4.1.2. Spark 4.2/4.3 would fail at the first Iceberg read or
  write. The slowest-moving piece sets the version: we take the newest 4.1 patch release.
- **Java 21** is the newest LTS that the Spark 4.1 image ships with Python.
- **Python 3.12** is supported by PySpark 4.1, MLflow 3.18 and Airflow 3.4 (which publishes a
  `-python3.12` image). The Python inside the Spark image is checked when that container is built.
- Everything else is the newest stable release on the decision date.

## Alternatives considered

**Object store** (local stand-in for S3)
- **SeaweedFS (chosen):** Apache 2.0, a full S3 API including the multipart and listing calls
  Spark and Iceberg need, widely used for local lakehouses, single container.
- Garage: lightweight and S3-compatible, but AGPL and fewer Iceberg examples.
- LocalStack S3: an AWS emulator aimed at testing applications, not at holding lakehouse data;
  some features are paid.
- MinIO: ruled out, community edition archived.
- Real S3 from the laptop: needs AWS credentials locally and in CI, internet, careful cleanup, and
  every mistake costs money. Deferred to Phase 10.

**Iceberg catalog** (local)
- **Lakekeeper (chosen):** Rust, very small memory footprint, stores catalog state in the Postgres
  we already run, Apache 2.0.
- `apache/iceberg-rest-fixture`: Iceberg's own test fixture; SQLite inside the container, not
  meant for real use, and two Iceberg releases behind (1.10.1).
- Apache Polaris 1.9.0: mature and Postgres-backed, but Java (heavier on a 24 GB laptop that also
  runs Spark, Kafka and Airflow) with more setup (realms, bootstrap credentials).

**Spark version**
- Spark 4.3.0: newest, but no Iceberg runtime exists for it yet. Rejected.
- Spark 3.5.x: supported by Iceberg, but an older major version; no reason to learn it now.

## Consequences
- **Lakekeeper is pre-1.0**, so a minor upgrade may change its API or configuration. Mitigation:
  exact pin, read release notes before bumping. Risk is bounded because Glue replaces it on AWS.
- **Spark upgrades are gated by Iceberg.** Bump Spark only after Iceberg ships a runtime for the
  new minor version; PySpark in `pyproject.toml` must move in the same PR.
- **Spark 4.1 on AWS:** EMR Serverless must offer a release with Spark 4.1 when we reach Phase 10.
  Check then; if not, revisit this ADR rather than silently running a different Spark.
- Shared Postgres saves RAM but couples services: one server going down takes Lakekeeper, MLflow
  and Airflow with it. Acceptable locally; on AWS each gets managed storage.
- Pinned versions go stale. Bumps are deliberate PRs that update this table. Automated update PRs
  (for example Dependabot) are a possible later addition, not adopted yet.
