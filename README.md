# Spool + PayGuard

**PayGuard** is a real-time payment fraud detection platform, built as a production-style MLOps
project. It protects **Spool**, a fictional gift shop for long-distance couples (Next.js, FastAPI,
Postgres, Stripe sandbox), whose traffic comes from a simulator that plays both honest customers and
fraudsters. Every checkout asks a decision service to approve, review, or decline. Chargebacks
arrive days later in simulated time and become training labels. PySpark builds point-in-time
features and training sets over an Iceberg lakehouse, MLflow tracks and versions the models, and
Airflow retrains when monitoring detects drift. A new model must pass a validation gate and run in
shadow before it is promoted. It runs on Docker Compose first, then Kubernetes, then AWS.

> **Status:** early. Phase 0 (setup) is nearly done: tooling, CI, and the local `core` platform
> (Postgres, object store, Iceberg catalog, MLflow) run today. The store and the ML loop are next.
> See [`docs/ROADMAP.md`](docs/ROADMAP.md).

## Architecture

```mermaid
flowchart TB
    subgraph store[Spool store]
        shopper[Shoppers] --> web[Web<br/>Next.js] --> api[Store API<br/>FastAPI]
        sim[Simulator<br/>customers + fraudsters] --> api
        api <--> db[(Postgres)]
    end

    subgraph online[Real-time decision]
        dec[Decision service] <--> redis[(Redis<br/>online features)]
        fp[Feature processor] --> redis
    end

    subgraph batch[Batch ML]
        lake[(Iceberg lakehouse)] <--> spark[PySpark jobs] --> mlflow[MLflow<br/>tracking + registry]
        mon[Drift monitoring] --> airflow[Airflow] --> spark
        lake --> mon
    end

    api -- "POST /decide" --> dec
    api -- outbox --> kafka{{Kafka<br/>store.events}}
    kafka --> fp
    kafka -- ingest --> lake
    mlflow -- "@champion" --> dec
```

| | Local | AWS (later) |
|---|---|---|
| Object store | SeaweedFS (S3 API) | S3 |
| Iceberg catalog | Lakekeeper | Glue Data Catalog |
| Batch engine | PySpark in Docker | EMR Serverless |
| Services | Docker Compose, then kind | EKS (Terraform, Argo CD) |

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (ML platform),
[`docs/STOREFRONT.md`](docs/STOREFRONT.md) (the store), [`docs/adr/`](docs/adr/) (decisions and
pinned versions).

## Run it locally

Needs [uv](https://docs.astral.sh/uv/), Node 26 with pnpm 12, Docker, and GNU Make.

```sh
make install   # Python deps from uv.lock + git hooks
make check     # lint, types, tests (what CI runs; integration tests need Docker)
make up        # start the core profile and wait until healthy
make up PROFILE=store   # the Spool store: web + store-api + Postgres + Redis + Mailpit
```

| Service | URL |
|---|---|
| MLflow UI | http://localhost:5000 |
| Lakekeeper (Iceberg REST) | http://localhost:8181 |
| Object store (S3 API) | http://localhost:8333 |
| Spool store (web) | http://localhost:3000 |
| Store API (docs at `/docs`) | http://localhost:8000 |
| Mailpit (catches all store email) | http://localhost:8025 |
| Postgres | localhost:5432 |

`make down` stops everything and keeps the data; `make clean` deletes the data too. `make help`
lists all targets. Local credentials live in `.env`, created from `.env.example` on first run.
