# PayGuard — Roadmap

Pace: 3–5 hours a week. Week counts are honest guesses, not deadlines.
Since 2026-12-06 (ADR-0009): light sessions, store scope cut to what the fraud story needs, and
exit questions deferred to one catch-up review at M0.
Legend: `[ ]` todo · `[x]` done · `(you)` I build it, Claude coaches and reviews ·
`(by hand)` I write the first one myself · **Drill** = break it on purpose and log what happened.

A phase is done when its checklist is ticked **and** I can answer its exit questions in
`docs/LEARNING.md`. Until M0 the exit questions wait for the M0 catch-up review (ADR-0009). Current phase is tracked in `docs/STATUS.md`.

## Milestones
| | Reached after | What I can show | Rough total |
|---|---|---|---|
| **M0** | Phase S7 | A working gift store: cart, gifting, gift cards, Stripe test payments, rules-based fraud review, simulator generating history | ~4.5 months |
| **M1** | Phase 2 | A Spark-built training set, a registered model making real checkout decisions, with CI | ~7 months |
| **M2** | Phase 8 | The full loop: store traffic → decide → drift → retrain → gate → shadow → promote. **Resume-ready here.** | ~9.5 months |
| **M3** | Phase 10 | The same system on Kubernetes and AWS, built with Terraform and GitOps | ~12.5 months |

If time gets tight, protect M2. The store's optional items and Phases 9–10 make the claim stronger;
M2 is the claim. M0 is already a solid full-stack project on its own.

---

## Phase 0 — Setup (1–2 weeks)
**Concepts:** reproducible environments, lockfiles, pre-commit, 12-factor config, why CI exists,
AWS account hygiene.
- [x] GitHub repo `spool` (Python package `payguard`); add these docs; `.gitignore` (data/, .env, mlruns/, *.parquet, .terraform/, *.tfstate*)
- [x] Move `claude-settings.json` to `.claude/settings.json` (permission guard for terraform/aws/push)
- [x] `uv` project, ruff, mypy, pytest, pre-commit, Makefile skeleton
- [x] **CI from day one:** GitHub Actions runs lint, types, tests on every PR
- [x] Branch protection on `main` requiring CI. Done 2026-12-06 with the public repo: ruleset
  "protect main" (PR required, 4 CI checks, no force push or deletion, squash only, no bypass)
- [x] Compose with profiles; `core` profile: Postgres, SeaweedFS, Lakekeeper (Iceberg REST catalog), MLflow
- [x] ADR-0001: stack and pinned versions (Python, Spark, Iceberg, Airflow 3.x, MLflow 3.x, object store)
- [x] AWS: MFA on root and IAM user, stop using root, **budget alarm** (about $10/month)
- [x] README v0: one paragraph and the architecture diagram
**Done when:** `make up` opens the MLflow UI, and a trivial PR goes green in CI.

---

# Part A — Storefront (Spool)
Full design, APIs, and data model: `docs/STOREFRONT.md`. Claude writes most of the frontend;
payment, gifting, gift card, risk, and event code is where I drive.
**Scope (ADR-0009):** only what the fraud story needs. Cut items wait in "Deferred until after M2"
below the store phases.

## Phase S1 — Skeleton (2–3 weeks)
**Concepts:** frontend/backend separation, same-origin API via rewrites, sessions vs JWTs, CSRF,
password hashing, migrations, generated API types.
- [x] Brand check for "Spool" (search "Spool gifts", USPTO trademark search, GitHub name);
      logo (thread unwinding from a spool) and a simple visual style
- [x] `apps/web` (Next.js 16, TypeScript strict, Tailwind, shadcn/ui), `apps/store_api` (FastAPI,
      SQLAlchemy async, Alembic); Compose profile `store` with Mailpit
- [x] Next.js proxy `/api/*` → FastAPI (`src/proxy.ts`, not a rewrite: ADR-0003)
- [x] Typed client generated from OpenAPI (`make api-client`; tests fail when it is stale)
- [x] `web` observability: JSON request logs and Prometheus metrics (separate port 9464) from Next.js OTel spans (ADR-0008)
- [x] Auth: signup, login, logout, `/auth/me`; argon2; server-side sessions; CSRF; login rate limit
  - [x] PR 1: users + sessions tables, argon2id, signup/login/logout/me, session cookie
  - [x] PR 2: CSRF synchronizer token + Fetch-Metadata check (ADR-0004); web client sends the token
  - [x] PR 3a: Redis, login and signup rate limits, fail open (ADR-0005)
  - [x] PR 3b: `devices` + `login_events`; device and IP on sessions; injected Clock (ADR-0006)
  - [x] PR 4a: Vitest in `apps/web` (happy-dom), API client CSRF tests, run in `make web-check`
  - [x] PR 4b: signup/login pages, header "signed in as", component tests; `GET /auth/session` (always 200)
  - [x] Validation errors (422) in the store's `{"error": ...}` format, schema included; 404/405/500 too
- [x] Catalog seed (~25 products across the six categories), home, category, and product pages;
      "demo store" banner
  - [x] API: `products` table, `store-api-seed` (idempotent upsert from `catalog.py`), `/categories`, `/products`, `/products/{slug}`
  - [x] Web: home with categories, `/c/[category]`, `/p/[slug]` (server components), category illustrations
- [x] CI jobs for both apps (lint, types, tests, build)
- [x] ESLint rule in `apps/web` banning database and Stripe server SDK imports (enforces ADR-0003); also bans `"use server"`
- [x] ADRs: Next.js frontend-only; sessions vs JWTs
- [x] (you, by hand) Write the `orders` table migration and its SQLAlchemy model yourself (design by me; code typed by Claude on request)
- [x] CI: slow `web` image build: arm64 `next build` under QEMU (127s vs 25s native). PRs now build amd64 only, main builds both (ADR-0007)
**Done when:** I can sign up, log in, and browse the catalog.

## Phase S2 — Cart and checkout (3–4 weeks)
**Concepts:** payment intents, authorization vs capture, server-side confirmation, webhooks,
idempotency keys, order state machines, price snapshots, PCI scope.
- [x] Stripe sandbox account; Stripe CLI forwarding webhooks locally (`make stripe-listen`)
- [x] Cart: guest cart by cookie, merge on login, quantities; header badge
- [x] Promo codes on the cart (`promo_codes`, `PUT/DELETE /cart/promo`, discount in `GET /cart`); checkout reserves a use
- [x] Saved addresses; ship-to-me checkout; flat shipping by country; `/cart/quote`
  - [x] Countries, flat shipping by zone, addresses API (#42, ADR-0010)
  - [x] `/cart/quote` and the checkout page: pick or add an address, show shipping and total (#44, #46)
- [x] `POST /cart/checkout` (server-side totals, line-item snapshot)
  - [x] `order_items` and `shipments` tables (#47); STOREFRONT §4 fixed to match ADR-0011
  - [x] Web: "Place order" calls checkout, then the payment step (with Stripe); browser-checked against the sandbox: paid, declined, 3DS
  - [x] When `/pay` declines an order, give back its promo use (checkout already does for the order it replaces)
- [x] `POST /orders/{id}/pay` with ConfirmationToken and server-side confirm, behind a `PaymentProvider` interface
  - [x] `payments` table, `PaymentProvider` interface, `FakeProvider`, `/pay` endpoint with order lock; a decline gives back the promo use (#50)
  - [x] `StripeProvider` (sandbox keys only), `make stripe-check` against the real sandbox: 6/6 (#51)
  - [x] A retry after a Stripe timeout with a *different* card: was a 500 (`IdempotencyError`). Now (ADR-0015) the order's one PaymentIntent is created and saved as `pending` first, then confirmed; a retry confirms the same intent. Checked against the sandbox (`make stripe-check`, 10/10)
  - [x] The web's retry after a lost answer is a new checkout, which replaced the charged order and charged again (found by tracing, reproduced on the stack). Now checkout cancels the replaced order's PaymentIntent at Stripe first; if it already succeeded, the order is paid and the web shows its thank-you page (ADR-0017). An abandoned 3D Secure no longer blocks the cart. One lock order everywhere: cart, then order
  - [x] Local Compose on `STORE_PAYMENT_PROVIDER=stripe`, and the web Payment Element (`GET /api/payments/config`, cards only, Link off)
  - [x] Rate-limit `/pay` per user, device and IP (STOREFRONT §4 step 5.1): attempts counted in Redis; while Redis is down, in each API process's memory (ADR-0016)
  - [x] Cart edits after checkout: any change cancels the unpaid order (via ADR-0017's cancel), so a live order always matches its cart; a login doesn't merge into a cart being paid for (ADR-0018)
- [x] Webhooks: signature check, `webhook_events` idempotency, worker processing (`store-worker`); 3DS order paid via webhook, browser-checked
  - [x] The confirmation page learns the webhook's answer: `GET /api/orders/{id}`, polled every 2 s for up to a minute (paid, declined, or "your bank is slow")
- [x] Order state machine with tests for every transition; 3DS `requires_action` path (`orders.settle`; 27 moves in `test_store_api_order_states.py`)
- [x] Add `orders.cart_id` with its FK (`carts` exists since #33); NOT NULL, many attempts per cart, at most one live order (partial unique index)
- [x] (you, by hand) Write the `carts` migration yourself (design recommended by Claude and accepted by me; migration, models and constraint tests typed by Claude on request)
- [x] Confirmation emails sent by the worker, caught by Mailpit (ADR-0013); browser-checked: paid with 4242, email in Mailpit
- [x] Playwright end-to-end: success card and declined card, confirmation email checked in Mailpit; CI job `e2e` (ADR-0014: fake provider)
- [x] Web client test: a 403 drops the cached CSRF token (needs the first non-session unsafe endpoint)
- [x] (you) Write the guest-cart merge logic and its tests (what if both carts have the same item?) (written by Claude on request; read `carts.py` and its tests for the M0 review)
- [x] (you) Implement `Idempotency-Key` handling on `/pay` and its test (design and `pay()` draft mine; model, fixes and tests by Claude on request)
- [x] **Drill:** call `/pay` twice with the same key: one charge. Send the same webhook twice: processed once.
**Done when:** I fill a cart, pay with a test card, and get a confirmation email.

## Phase S3 — Gifting (2 weeks)
**Concepts:** modeling one-to-many fulfillment, snapshots vs references, scheduled work on a
clock, presigned uploads, validating untrusted files.
- [x] "Who is this for?" checkout step: me / someone else; recipient, gift message, hide prices (recipient from the address book; message cleaned by `text.clean_text`; shown in the confirmation email)
- [x] `shipments` table; order items assigned to shipments; flower delivery dates with country rules (orders split into a parcel and a dated flower delivery, shipping per delivery, ADR-0019)
- [x] Fulfillment simulator in the worker: per-country transit times on the injected `Clock` (`fulfillment.py`; moves stamped with the time they were due; declined and replaced orders cancel their shipments)
- [x] Engraving personalization with validation (`text.clean_engraving`; part of the cart line, copied into the order and shown in the email)
- [x] Web: disable "Place order" while the chosen flower day is closed (the server already refuses it with the reason)
- [x] (you) Write the shipment state machine and its tests (design and first draft mine; fixes and tests by Claude on request) (`shipments.py`: 8 moves, pure)
**Done when:** I send flowers to another country for a chosen date and the shipment reaches
`delivered` on the sim clock.

## Phase S4 — Gift cards (2 weeks)
**Concepts:** stored value, append-only ledgers, reservations, race conditions and row locking,
enumeration attacks, why fraudsters love gift cards.
- [x] Buy e-gift cards with recipient email, message, send date; codes hashed, shown once (`gift_cards.py`; the code is made when the email is sent, ADR-0021; no address, shipping or promo discount for them)
- [x] `gift_card_ledger`; balance = sum of entries; reserve on apply, spend on payment, release on failure
  - [x] The ledger: append-only (a trigger refuses changes), signed entries, balance = their sum, opened when the code is sent (`gift_card_ledger.py`)
  - [x] `reserve`: locks the card, then reads, checks and writes (the `(you)` task below)
  - [x] Release and spend, when the order fails or is paid
- [x] Redeem at checkout (partial or full); orders paid fully by gift card (ADR-0023)
  - [x] API: the quote shows it, checkout reserves it, `/pay` needs no card when nothing is left
  - [x] The code field on the checkout page, and no card form when nothing is left to pay
- [x] End abandoned unpaid orders after a while (worker): an unfinished 3D Secure keeps gift card
      money and promo uses held (found while building ADR-0023). `abandoned.py`: an hour after
      checkout (`orders.pay_by`), payment canceled at Stripe first; one that went through after
      all is paid, so it also repairs a lost webhook
- [x] Balance check with strict rate limits; failed lookups recorded (`gift_cards_api.py`, page `/gift-cards`; every check counts, right code or not; the Kafka event comes with S5)
- [x] Admin void (`admin_api.py`, API only; `audit_log`, `make admin EMAIL=...`; money that an
      unpaid order gives back later is voided too, ADR-0024)
- [x] Void the unspent balance on a dispute (`payment_events.py`: the order becomes `disputed`; bank
      inquiries change nothing until they become a real dispute)
- [x] Resend a lost gift card email: a new code that retires the old one (nobody can look a code up,
      ADR-0021). Admin API; always to the original address; also for emails that never got through
- [x] (you, by hand) Write the reservation logic with a row lock, and a test that redeems the
      same card on two orders concurrently (written by Claude on request, step by step; explain
      `reserve` in `gift_card_ledger.py` for the M0 review)
- [x] **Drill:** concurrent redemption: the balance never goes negative.
**Done when:** I buy a gift card, redeem it on another account, and check its balance.

## Phase S5 — Events (2 weeks)
**Concepts:** dual-write problem, transactional outbox, at-least-once delivery, event schemas and
versioning, device identification.
- [x] Kafka in Compose (moves up from Phase 3); topic `store.events` (`make up PROFILE=stream`; 3 partitions; stamped with arrival time, so simulated dates aren't deleted)
- [x] Device-ID cookie, `login_events`, IP capture (built in S1: `devices.py`, `auth.py`; orders and gift card lookups have both too)
- [x] `outbox_events` written in the same transaction; `store-relay` publishes and marks sent (ADR-0026). Kafka is in the `store` profile
- [x] Event schemas (shared pydantic models) for every event in STOREFRONT.md §9 (`payguard.common.schemas`; versioned per event type, ADR-0025)
- [x] ~~(you, by hand) Write the outbox relay loop yourself~~ Claude wrote it when I asked (`relay.py`, ADR-0026); in the M0 review queue
- [x] **Drill:** stop Kafka, place three orders, start Kafka. All events arrive, none duplicated downstream. (2027-01-01: 12 of 12, 0 duplicates; LEARNING.md drill log)
- [x] Clean up published outbox rows older than Kafka's retention (the relay, every 5 minutes; ADR-0026)
**Done when:** every store action appears in Kafka exactly as designed.

## Phase S6 — Risk hook and review queue (2 weeks)
**Concepts:** synchronous risk calls, timeouts and fallbacks, rules engines, cold start, manual
capture, holding fulfillment, review SLAs, audit logs.
- [x] PayGuard decision service v0 (`POST /decide`): **rules only** (velocity caps, blocklists,
      gift card limits for new accounts, address reuse) with features from Redis.
      Done: the service, rules and its own Redis history (`payguard.serving`, ADR-0027; address
      reuse is recorded, no rule: a candidate for my rule). Image and Compose service
      `decision-service` in the `store` profile
- [x] Store calls `/decide` with a timeout; fallback policy (ADR); `risk_decisions` table (`risk.py`, ADR-0028: allow ≤ $40 without gift cards, else review, never block; `risk.decided` events). `review` proceeds like `allow` until the next box
- [x] `review` → manual-capture hold, shipments `on_hold`, gift cards not issued; approve →
      capture, release, issue; reject → cancel everything. Distinct fake cards (#112), manual capture in both providers (#113), the hold (#114, also after 3D Secure via `amount_capturable_updated`), approve/reject (`POST /api/admin/reviews/{id}/decision`, `reviews` table) and the store's own reject at 6 days (ADR-0029)
- [x] A rejected customer gets a neutral "we couldn't confirm your order, nothing was charged" email, never why (ADR-0029); e2e: a real rule holds a $456 order, approve and reject (`review.spec.ts`)
- [x] Refunds (`refund.created`, ADR-0030): a full refund undoes the sale like a dispute (order `refunded`, gift cards voided, unshipped boxes canceled); a partial one is only recorded (`partially_refunded`); `refunds` table, `payment.refunded` with Stripe's reason
- [ ] Refunds that fail (`refund.failed`) or are canceled in the Dashboard: record them and show them to a person (the order stays refunded, the safe side; ADR-0030)
- [x] Admin pages: review queue and review page (`/admin/reviews`, `/admin/reviews/[orderId]`): sorted by `due_at` (the deadline, or sooner when the florist needs flowers confirmed); risk reasons, address reuse, the customer's other orders; approve/reject with a note; e2e decides through the pages. No reviewer assignment (one admin)
- [x] Blocklist with a durable source of truth (Postgres, copied to Redis) before anything writes to it (ADR-0027, ADR-0031): a reject blocks what the reviewer ticks (card and account by default), `blocklist` table, `blocklist.changed` on the compacted `store.blocklist` topic, `/admin/blocklist` to remove entries; `payguard-blocklist-sync` copies the topic into Redis with its position next to the sets, rebuilds when Redis comes back empty, and `/decide` answers 503 until loaded. e2e: a rejected customer's next payment is declined, and goes through once the entry is removed
- [ ] Admin view of `failed` webhook events (contradictions, gave up after retries) and `failed` emails (moved from S2)
- [ ] (you) Write one rule yourself, with tests
- [ ] **Drill:** stop the decision service mid-checkout. The fallback applies and a metric shows it.
**Done when:** a rule holds an order; approving it captures the money, ships, and issues gift cards.

## Phase S7 — Simulator (3–4 weeks) → M0
**Concepts:** synthetic data design, ground truth vs observed labels, label noise, seasonality,
controlled drift, rate limits, simulated time.
- [ ] `apps/simulator`: personas from STOREFRONT.md §5; scenarios in `scenarios/*.yaml`
- [ ] `FakeProvider`; injected `Clock`; sim clock wiring
- [ ] **Backfill mode:** ~400 simulated days (covers a full Valentine's season) → lakehouse
- [ ] **Live mode:** Stripe sandbox, ~1 order/sec, accelerated clock
- [ ] Ground truth (`sim_truth`) and delayed chargebacks, including friendly fraud
- [ ] (you) Design one new fraud persona and its scenario file
- [ ] **Drill:** run live mode for one simulated week. Which personas did the rules catch? Which slipped through?
- [ ] **Drill:** run the code guesser. Rate limits stop it, events record it.
- [ ] **M0 catch-up review:** every unchecked exit question from Phase 0 and S1–S7 in
      `docs/LEARNING.md`, plus the STATUS review queue, before Phase 1 starts (ADR-0009)
**Done when:** history sits in the lakehouse, and a live run fills the review queue.

## Deferred until after M2 (ADR-0009)
Cut to reach M2 sooner. None of these adds a fraud pattern the model needs.
- `POST /buy-now` (S2)
- Order tracking page; shipped and delivered emails (S3)
- Split pairs: one half to me, one to them (S3)
- Voice messages: browser recorder, presigned upload, worker checks length and type (S3)
- Admin pages beyond the review queue: overview, orders, shipments, gift cards, user timeline (S6)
- Phase S8 below

## Phase S8 — Care package subscription (deferred, see above)
- [ ] Monthly care package via Stripe Billing; first payment through `/decide`; renewals scored from webhooks
**Done when:** subscribe, renew, and cancel all work end to end.

---

# Part B — ML platform

## Phase 1 — Lakehouse, Spark features, baseline model (4–5 weeks)
**Concepts:** lakehouse layers, Iceberg snapshots and time travel, Spark execution (lazy
evaluation, jobs/stages/tasks, partitions, shuffles), window functions, class imbalance,
time-based splits and leakage, point-in-time correctness, PR-AUC vs ROC-AUC, precision and recall
at a review budget, cost-based thresholds, calibration, experiment tracking, data validation.
- [ ] Spark container (local mode, memory cap) that can write and read a test Iceberg table via
      Lakekeeper; re-check ADR-0001 versions first (moved from Phase 0: not needed until here)
- [ ] Spark job `ingest`: backfilled `store.events` → `raw.store_events` (Iceberg)
- [ ] Spark job `staging`: one row per payment attempt with order, user, device, card context;
      dedup on `event_id` → `staging.payment_attempts`
- [ ] Data checks: Pandera on a sample, plus row-count and null-rate checks in Spark; fail loudly
- [ ] Labels from `labels.chargebacks` with the maturity window; `sim_truth` used **only** to
      measure how noisy those labels are
- [ ] EDA notebook (DuckDB or Spark on the Iceberg tables): fraud rate by persona-free signals,
      decline rates, velocity patterns; note how synthetic it looks
- [ ] Baseline model notebook: explore features and a first model, then move what works into
      `src/payguard/` with tests (the notebook stays as the record of why)
- [ ] `features/spec.py`, then Spark job `features`: request features (amount, category, account
      age, country mismatches, promo use, seconds on checkout) **and** point-in-time velocity
      features (attempts, declines, distinct cards per device/IP/user/card in 1h/24h) →
      `features.payment_attempts`
- [ ] (you, by hand) Write one rolling feature yourself with a Spark window and `rangeBetween`
- [ ] Unit test (small DataFrame) proving a rolling feature can't see the future
- [ ] Spark job `training_set`: join features and labels for a window → `training.<window>`;
      record the Iceberg snapshot ID
- [ ] Time-based train/validation/test over the backfilled history (keep the second Valentine's season out of training for the drift drill)
- [ ] Logistic regression and LightGBM, tracked in MLflow (params, metrics, plots, data window, git SHA)
- [ ] Threshold from expected cost and analyst capacity; reliability plot and Brier score
- [ ] Register as `payguard-fraud`, alias `@champion`
- [ ] `docs/model-card.md` v0, including the synthetic-data limitation
- [ ] (you) Add one feature of your own, compare runs in MLflow, write three sentences on the result
- [ ] **Drill:** do a random split on purpose, compare metrics with the time split, explain the gap
- [ ] **Spark drill:** open the Spark UI for the `features` job. Find the shuffle, count the
      stages, explain each one. Then change `spark.sql.shuffle.partitions` and predict the effect
      before re-running.
- [ ] **Spark drill:** rewrite one feature as a Python UDF, time both versions, explain the gap.
- [ ] **Iceberg drill:** query `staging.payment_attempts` as of an older snapshot (time travel).
- [ ] Compare the model with the S6 rules on the same holdout: what does ML catch that rules miss?
**Done when:** a registered champion exists, its MLflow run points to the Iceberg snapshot it
trained on, and I can explain every number on its MLflow page.

## Phase 2 — Serving MVP (2–3 weeks) → M1
**Concepts:** loading from a registry, request validation, latency budgets, containers
(multi-stage, non-root, multi-arch), liveness vs readiness.
- [ ] Upgrade the decision service from S6: rules first, then the `@champion` model; `/health`,
      `/ready`, `/metrics`, `/model-info`
- [ ] Response matches STOREFRONT.md §7: decision, score, rules fired, reasons (SHAP), model version
- [ ] Latency budget: p99 under the store's timeout; measure it from the store's side too
- [ ] Dockerfile: multi-stage, slim, non-root; builds for arm64 and amd64
- [ ] Unit tests plus an integration test against the running container
- [ ] Load test (Locust or k6): record p50/p95/p99 and where it falls over
- [ ] ADR: how the scorer gets its model (image, startup, or poll-and-swap)
- [ ] (you) Add request validation for one bad-input case, with a test
- [ ] (you, by hand) **Kubernetes taster:** write a Deployment and Service for the scorer in
      `infra/k8s-by-hand/`, run it on kind, hit it with curl, delete a pod and watch it come back.
      One session. No Helm yet.
- [ ] **Drill:** start the scorer with MLflow down. What should `/ready` say? Make it true.
**Done when:** a checkout in the store is decided by the model, and the admin page shows why.

## Phase 3 — Streaming (3–4 weeks)
**Concepts:** event time vs processing time, partitions, keys and consumer groups, at-least-once
and idempotency, dead-letter queues, online vs offline features, training/serving skew,
fallbacks and timeouts.
- [ ] Kafka (from S5) and Redis in the `stream` profile; invalid events go to `store.events.dlq`
- [ ] **Sim clock:** ticks on `sim.clock`, current sim time in Postgres and Prometheus
- [ ] Feature processor: consumes `store.events`, keeps velocity features in Redis from the spec
- [ ] Decision service reads features with a timeout and a documented fallback when they're missing
- [ ] Real-time subtlety: include the current request in velocity features even though its event
      hasn't been processed yet; test it
- [ ] **Feature logging:** the decision service logs every decision with the feature vector used
      (idempotent upserts); publishes `transactions.scored`
- [ ] **Parity test:** same events through the Spark (offline) and Python (online) paths give the
      same features; runs in CI. This is the most important test in the repo.
- [ ] (you) Add one rolling feature end to end: offline, online, parity test
- [ ] **Drill:** kill the feature processor mid-run, restart it. Prove nothing was lost or double-counted.
- [ ] **Drill:** send malformed events. Confirm they hit the DLQ and the stream keeps moving.
**Done when:** a simulated week of live traffic is decided with fresh features and logged.

## Phase 4 — Feedback loop (1–2 weeks, time-boxed)
**Concepts:** human-in-the-loop labeling, feedback loops, selection bias, explanations for operators.
The review queue already exists from S6; this phase is about what its labels mean.
- [ ] `review.decided` events become early labels next to chargebacks
- [ ] Admin `/admin/model` page: champion version, block/review rates, sim time, recent performance
- [ ] Analysis notebook: blocked orders never get a true label. Measure the bias with `sim_truth`.
- [ ] (you) Add a small holdout: a random 1% of would-be-blocked orders go to review instead.
      Explain why real fraud teams do this.
**Done when:** I can show, with numbers, how blocking hides labels and what the holdout recovers.

## Phase 5 — Training pipeline in Airflow and Spark (3–4 weeks)
**Concepts:** pipelines as code, idempotent and backfillable tasks, label maturity, validation
gates, champion/challenger, lineage, incremental Spark processing, `MERGE INTO`, partition
overwrite, data skew, broadcast joins.
- [ ] `pipelines` profile: Airflow 3.x with LocalExecutor plus Spark; note the differences from what I use at work
- [ ] ADR and implementation: sim-clock ticks trigger DAGs with `window_start`/`window_end`
- [ ] Airflow task exports each simulated day of the Postgres prediction log, labels, and
      decisions into `raw` (Iceberg)
- [ ] Spark job `label_join`: predictions + chargebacks + decisions, respecting the maturity
      window; incremental and idempotent (`MERGE INTO`)
- [ ] Spark jobs run from Airflow with the window passed in as arguments, never `now()`
- [ ] (you, by hand) Write the first DAG skeleton for `train_model` yourself; Claude fills in tasks
- [ ] `train_model`: select matured window → validate → features → train → evaluate → gate → register `@challenger`
- [ ] ADR: train on logged features or recompute offline
- [ ] Gate: PR-AUC vs champion on the same holdout, recall at review budget, slices, calibration, latency
- [ ] (you, by hand) Implement one gate check yourself, with tests
- [ ] Gate report saved to MLflow on pass **and** fail
- [ ] **Drill:** train a deliberately bad model (shuffled labels). The gate must reject it.
- [ ] **Drill:** run the same DAG window twice. Nothing should be duplicated.
- [ ] Spark job `backfill`: recompute all offline features when a feature definition changes,
      write a new snapshot, retrain from it
- [ ] Spark job `analytics`: daily fraud rate, model performance by slice → `analytics.*`
- [ ] **Spark drill (skew):** make one merchant hold 30% of transactions, run `features`, find the
      straggler task in the Spark UI, fix it (salting or AQE skew-join settings), compare times.
- [ ] **Spark drill (joins):** force a sort-merge join, then a broadcast join, on the same query;
      read both `explain()` outputs and explain when each wins.
**Done when:** a tick-triggered run produces a challenger with a readable pass/fail report, and a
backfill after a feature change produces a new training snapshot.

## Phase 6 — CI/CD for code and models (2 weeks)
**Concepts:** CI vs CD vs CT, the test pyramid for ML, immutable image tags, supply-chain basics.
- [ ] Build and push multi-arch images to GHCR on merge, tagged with the git SHA
- [ ] Image vulnerability scan in CI; third-party actions pinned to commit SHAs
- [ ] ML checks in CI on a small sample: schema, parity test, Spark job unit tests (local mode),
      training smoke test, gate unit tests
- [ ] UI lint and build job
- [ ] (you, by hand) **Terraform taster:** one small module for free resources only (S3 bucket,
      ECR repo, the budget alarm). `init`, `plan`, read the plan aloud, `apply`, `destroy`.
- [ ] **Drill:** open a PR that breaks feature parity. CI must block it.
**Done when:** merging to `main` publishes scanned, SHA-tagged images.

## Phase 7 — Monitoring and drift (3–4 weeks)
**Concepts:** data vs prediction vs concept drift, PSI/KS/Jensen-Shannon, reference windows,
delayed-label performance, SLIs and SLOs, alert fatigue.
- [ ] `monitoring` profile: Prometheus, Grafana, Alertmanager
- [ ] Scrape `web` on :9464 and store-api `/metrics`; propagate `traceparent` web → store-api so a
      web request and its API call share a trace (ADR-0008)
- [ ] System dashboard: latency percentiles, errors, consumer lag, DLQ rate; two SLOs written down
- [ ] `drift_check` DAG per simulated day: Evidently feature and prediction drift vs the training
      reference; metrics to Postgres by sim time; HTML reports to the object store
- [ ] (you, by hand) Compute PSI for one feature yourself before using Evidently, and compare
- [ ] ML dashboard from Postgres: drift per feature, flag rate, precision/recall on matured labels
- [ ] Alert rules to a human channel for SLO breaches and threshold drift, and
      `store_worker_reviews_due_soon > 0` (a held order a day from being rejected unseen, ADR-0029),
      and `payguard_blocklist_ready == 0` or `payguard_blocklist_lag > 0` for minutes (the store
      is deciding by fallback, or a block hasn't reached PayGuard; ADR-0031)
- [ ] Simulator scenarios: `valentines_season` (legit shift), `gift_card_ring`, `reship_hub_shift`, `schema_break`
- [ ] **Drill (the big one):** run each scenario. Before each, predict which monitor fires first
      and whether performance drops. Record prediction vs reality in `docs/LEARNING.md`.
- [ ] `docs/runbook.md`: for each alert, what it means and what to do
**Done when:** `new_fraud_ring` visibly hurts performance and the dashboards show it.

## Phase 8 — Continuous training loop (2–3 weeks) → M2
**Concepts:** retrain policy, drift- vs schedule-triggered retraining, shadow deployment,
promotion, rollback, what should stay manual.
- [ ] ADR: retrain policy (signals, thresholds, cooldown, what needs a human)
- [ ] `drift_check` triggers `retrain_on_drift` when the policy is met
- [ ] Scorer shadow mode for `@challenger`; shadow-vs-champion comparison report
- [ ] Promotion step (manual approval first); scorer swaps models without a restart
- [ ] `make rollback` and a runbook entry
- [ ] (you) Record the demo: drift → retrain → gate → shadow → promote → recovery
- [ ] **Drill:** promote a bad model on purpose, notice it from the dashboards, roll back, time it.
- [ ] **Drill:** run `schema_break`. Confirm the system does **not** retrain.
- [ ] README updated with the demo and real numbers; first resume bullets drafted
**Done when:** the loop runs end to end with one command and I can narrate every step.

## Phase 9 — Kubernetes (4–5 weeks)
**Concepts:** pods, Deployments vs StatefulSets, Services, ConfigMaps and Secrets, probes,
requests and limits, autoscaling, Helm, operators, GitOps.
- [ ] (you, by hand) Extend the Phase 2 manifests: ConfigMap, Secret, probes, requests/limits
- [ ] Helm chart for web, store-api, store-worker, decision service, feature-processor, simulator
      (Claude converts my manifests; I review the diff)
- [ ] Operators and official images, no Bitnami: Strimzi (Kafka), CloudNativePG (Postgres), Redis, MLflow
- [ ] HPA on the scorer API; KEDA scaling the scorer consumer on Kafka lag; verify with the load test
- [ ] Argo CD syncing the chart from git
- [ ] kube-prometheus-stack; dashboards carried over
- [ ] ADR: what runs in the cluster and what stays in Compose (RAM budget)
- [ ] (you) Add a PodDisruptionBudget and explain what it protects against
- [ ] **Drill:** delete a scorer pod under load. Any failed requests? Why or why not?
- [ ] **Drill:** deploy an image tag that doesn't exist. Watch the rollout, then roll back.
- [ ] **Drill:** `kubectl edit` a deployment by hand and watch Argo CD react.
**Done when:** the system runs on kind and a git commit is the only way I deploy.

## Phase 10 — AWS with Terraform (3–4 weeks, costs money) → M3
**Concepts:** state and locking, modules, VPC basics, IAM least privilege, workload identity,
OIDC for CI, cost control.
Work in short sessions. Estimate cost before the first apply (EKS bills hourly for the control
plane, the nodes, and any NAT gateway). Destroy at the end of every session.
- [ ] Remote state in S3 with native locking
- [ ] (you, by hand) Grow the Phase 6 module: ECR repos, S3 buckets, GitHub OIDC role
- [ ] Network and EKS modules (small or spot nodes; Graviton is an option since images are multi-arch)
- [ ] CI pushes to ECR through OIDC; Argo CD on EKS deploys the same chart
- [ ] Pods reach S3 without keys (IRSA or EKS Pod Identity); MLflow artifacts on S3
- [ ] Lakehouse on AWS: Iceberg tables on S3, Glue Data Catalog, Athena workgroup with a
      per-query scan limit. Unlike EKS, these cost almost nothing idle, so they can stay up.
- [ ] Spark jobs on **EMR Serverless**, submitted by Airflow; compare runtime and cost per run
      with local mode
- [ ] (you) Query the training tables from Athena and DuckDB; confirm both see the same snapshot
- [ ] `make aws-up` / `make aws-down`; a check that confirms nothing is left running
- [ ] (you) Change one variable, read the `plan` diff aloud before applying
- [ ] Record the demo on EKS, capture cost for the session, destroy
- [ ] **Drill:** `apply` twice in a row. What changed the second time, and why does that matter?
**Done when:** apply, demo, destroy works repeatably and I know what each hour costs.

## Phase 11 — Stretch (choose by what job postings ask for)
- [ ] Canary releases with Argo Rollouts and automatic rollback
- [ ] Feast feature store replacing the hand-rolled Redis and offline features
- [ ] Serve the same model on a managed or framework stack (SageMaker endpoint, KServe, or BentoML) and compare
- [ ] Schema registry with Avro or Protobuf; practice a compatible and an incompatible change
- [ ] Spark Structured Streaming for the feature processor (watermarks, stateful aggregations,
      checkpoints), compared with the plain Python consumer
- [ ] Batch rescoring of all history with a challenger, in Spark
- [ ] Databricks Free Edition taster: read a copy of the Iceberg tables, run one Spark job, log to its MLflow
- [ ] dbt models for the `analytics` layer (dbt-athena)
- [ ] A/B test between two models with a significance check
- [ ] OpenTelemetry tracing across browser → web → store-api → decision service
- [ ] Data versioning with DVC or lakeFS
- [ ] Second model on the same platform: the song recommender

## Phase 12 — Portfolio polish (finish at M2, refresh at M3)
- [x] Make the repo public (trim CLAUDE.md "About me" first), then turn on branch protection on `main` requiring the `check` job
      (2026-12-06: MIT license, noreply email, About me and How we work moved to private imported files)
- [ ] README: problem, diagram, demo GIF, how to run, results, limitations
- [ ] Three-to-five-minute demo video of the drift → retrain → promote loop
- [ ] Write-up: three things that surprised me, with evidence from the drill log
- [ ] Resume bullets with measured numbers (latency, throughput, time to detect drift, recovery)
- [ ] Whiteboard the architecture from memory; defend every ADR out loud
