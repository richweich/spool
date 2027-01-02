# Learning log

This is the file that turns the project into interview answers. Claude updates it at the end of
each session; I can edit it any time.

How to use it:
- **Exit questions** gate each phase. Until M0 they are deferred to one catch-up review at the
  end of S7 (ADR-0009). I answer them out loud or in writing, without looking.
  Claude marks `[x]` only when the answer would hold up in an interview.
- **Drill log** records every time we broke something on purpose.
- **Interview bank** collects good questions that came up, with short model answers in my words.

---

## Exit questions by phase

### Phase 0 — Setup
- [x] Why commit a lockfile? What can go wrong without one?
- [ ] What does CI catch that running tests on my laptop doesn't?
- [ ] Why is using the AWS root user a bad habit even on a personal account?

### Phase S1 — Store skeleton
- [x] Why route the browser to FastAPI through a Next.js rewrite instead of calling it directly?
- [x] Server-side sessions vs JWTs: what did I pick, and how do I log a user out everywhere?
- [x] What attack does a CSRF token stop, and why does SameSite=Lax not fully cover it?
- [ ] Why argon2 instead of SHA-256 for passwords?

### Phase S2 — Cart and checkout
- [ ] Authorization vs capture: what happens to the customer's card at each step?
- [ ] Why confirm the payment on the server instead of in the browser?
- [ ] What does an idempotency key protect against? Walk through a retry after a timeout.
- [ ] Why can webhooks arrive twice or out of order, and how does my code handle it?
- [ ] Why does using the Payment Element keep card numbers off my servers, and why does that matter?
- [ ] Why snapshot prices into `order_items` instead of reading the product price later?
- [ ] A client sends a modified price in the add-to-cart request. What happens, and why?

### Phase S3 — Gifting
- [ ] Why snapshot the recipient address into the shipment instead of pointing to the saved address?
- [ ] In this store, shipping abroad is normal. Which signals separate a loving partner from a reshipper?
- [ ] What can go wrong with a user-uploaded audio file, and what do I check before accepting it?

### Phase S4 — Gift cards
- [ ] Why do fraudsters target gift cards more than physical products?
- [ ] Why a ledger instead of a balance column? What does it make easy that a column makes hard?
- [ ] Two orders redeem the same card at the same moment. Walk through why the balance can't go negative.
- [ ] How would someone enumerate gift card codes, and what stops them here?

### Phase S5 — Events
- [ ] What is the dual-write problem? Show how it would lose or invent an order.
- [ ] How does the transactional outbox fix it, and what guarantee does it give consumers?
- [ ] How do I evolve an event schema without breaking the feature processor?
- [ ] Why does each event type have its own version instead of one for the topic?
- [ ] Which IDs in an event are hashed and which aren't, and why the difference?
- [ ] Why does the relay set `published_at` only after Kafka confirms, and what does that cost consumers?
- [ ] Why can't the relay keep a "last id sent" cursor? (ids are given at insert, rows commit later)
- [ ] Why is the relay its own process and not a step in the worker? What does two relays at once break?
- [ ] Why are published outbox rows kept for 7 days and then deleted, and why never the unpublished ones?

### Phase S6 — Risk hook and review
- [ ] Fail open vs fail closed when the decision service is down: what did I choose and why?
- [ ] Why put the store's call to `/decide` under a strict timeout?
- [ ] Why start with rules before any model? What do rules do better than models, forever?
- [ ] An order is in review for too long. What happens to the authorization?
- [ ] Why do the velocity windows run on the request's event time, and why an upper bound too?
- [ ] Why does `/decide` answer 503 when Redis is down instead of deciding without history?
- [ ] Why does a blocked customer see exactly the same message as a bank decline?
- [ ] The store waits 150 ms for PayGuard. Why bound the whole call and not just the connection?
- [ ] Review holds the card's money (manual capture) instead of charging and refunding. What does a hold give the store, and what does it cost (7 days, and no switching while 3D Secure waits)?
- [ ] The store rejects an unreviewed order at day 6. Why not approve it, or let the hold run out? And why does that reject carry no reviewer, for the labels later?
- [ ] The review queue sorts by one due time, not oldest first. What goes into it, and what would go wrong with oldest first on a Friday full of flower orders?
- [ ] A full refund voids the order's gift cards but a partial one doesn't. Why not void "the refunded part"? And why listen to `refund.created`, not `charge.refunded`?
- [ ] A reject blocks the card and the account by default, not the device or the address. Why? And why is the blocklist in the store's Postgres, sent to PayGuard on a compacted topic, instead of only in PayGuard's Redis or on `store.events`?
- [ ] The blocklist sync keeps its Kafka position in Redis, not as a committed consumer offset. What goes wrong with committed offsets when Redis restarts empty? And why does `/decide` answer 503 until the copy is loaded, instead of deciding without it?

### Phase S7 — Simulator
- [ ] What's the difference between `sim_truth` and chargeback labels, and why can't the model use `sim_truth`?
- [ ] Why add friendly fraud and legit-but-risky personas?
- [ ] Why have a FakeProvider at all when Stripe's sandbox exists?

### Phase 1 — Data and baseline model
- [ ] Why is a random train/test split wrong for this data? What exactly leaks?
- [ ] Give an example of a feature that looks fine but isn't point-in-time correct.
- [ ] Fraud is about 0.5% of transactions. Why PR-AUC and not accuracy or ROC-AUC?
- [ ] How did I pick the decision threshold? What changes if analyst capacity is cut in half?
- [ ] What does "well calibrated" mean, and when does it matter for a fraud score?
- [ ] Why keep a logistic-regression baseline next to LightGBM?
- [ ] Spark: what is lazy evaluation, and what actually triggers a job?
- [ ] Spark: in the `features` job, which operation caused a shuffle, and why can't Spark avoid it?
- [ ] Spark: jobs vs stages vs tasks. How many tasks ran, and what decided that number?
- [ ] Spark: why are Python UDFs slow compared with built-in functions? What did my timing show?
- [ ] Spark: how does `rangeBetween` on event time keep a rolling feature point-in-time correct?
- [ ] Iceberg: what is a snapshot, and how does my MLflow run use one?
- [ ] Why use Spark here when DuckDB would be faster on this data? Where is the crossover?

### Phase 2 — Serving
- [ ] Liveness vs readiness: what should each one check for a model server?
- [ ] Model baked into the image, loaded at startup, or polled from the registry: trade-offs?
- [ ] Why multi-stage builds and a non-root user?
- [ ] My p99 latency is much worse than p50. Name three likely causes and how I'd check each.
- [ ] Kubernetes taster: what did the Deployment do when I deleted the pod, and what did the Service do?

### Phase 3 — Streaming
- [ ] Why is the partition key the card ID? What breaks with a random key?
- [ ] Where can duplicates come from in this pipeline, and what makes it safe anyway?
- [ ] Define training/serving skew. How does this repo prevent it, and how does it detect it?
- [ ] A card's features aren't in Redis when a transaction arrives. What does the scorer do, and why that choice?
- [ ] Event time vs processing time: where would wall-clock time give a wrong answer here?
- [ ] What is a dead-letter queue for, and what would happen without one?

### Phase 4 — Feedback loop
- [ ] Analysts only label what the model flags. What bias does that create in the labels?
- [ ] Blocked orders never get a true label. How does the random holdout help, and what does it cost?
- [ ] What's the risk of showing SHAP reasons to an operator as if they were causes?

### Phase 5 — Training pipeline
- [ ] What is the label maturity window? What happens if I train on yesterday's transactions?
- [ ] What makes a task idempotent, and why do retries and backfills depend on it?
- [ ] For each gate check: what failure would slip into production without it?
- [ ] Why score champion and challenger on the same holdout instead of comparing stored metrics?
- [ ] From a model version in MLflow, how do I trace back to the data and code that produced it?
- [ ] Spark: what is data skew, how did I spot it in the Spark UI, and what fixed it?
- [ ] Spark: broadcast join vs sort-merge join. When does each win, and what does AQE change?
- [ ] Spark/Iceberg: how is `label_join` idempotent? `MERGE INTO` vs overwriting partitions?
- [ ] My offline features are in Spark and online features in Python. How do I know they agree?
- [ ] When would I partition an Iceberg table by day, and when would that hurt?

### Phase 6 — CI/CD
- [ ] CI vs CD vs CT, one sentence each.
- [ ] Why tag images with the git SHA instead of `latest`?
- [ ] Which ML problems can CI catch, and which can only show up in production?
- [ ] Terraform taster: what is in the plan output, and what did `destroy` actually do?

### Phase 7 — Monitoring and drift
- [ ] Data drift, prediction drift, concept drift: define each with an example from my scenarios.
- [ ] A drift alert fires but precision and recall are fine. What do I do?
- [ ] Why watch prediction drift when I already measure real performance?
- [ ] What does PSI measure, and what are two ways it can mislead?
- [ ] What are my two SLOs, and why those numbers?
- [ ] How do I choose the reference window for drift, and when should it change?

### Phase 8 — Continuous training
- [ ] When is retraining the wrong response to drift?
- [ ] Shadow vs canary vs A/B test: what does each one tell me, and what does each risk?
- [ ] Walk through a rollback: what changes, where, and how long until traffic is on the old model?
- [ ] Which steps in my loop are still manual, and why did I keep them manual?
- [ ] What could make automatic retraining make things worse?

### Phase 9 — Kubernetes
- [ ] Deployment vs StatefulSet: which of my components is which, and why?
- [ ] Requests vs limits: what happens when a pod exceeds its CPU limit? Its memory limit?
- [ ] Why scale the consumer on Kafka lag instead of CPU?
- [ ] What does Argo CD do when someone edits a Deployment by hand?
- [ ] What does a Helm chart give me over plain manifests, and what does it cost?
- [ ] Trace a request from outside the cluster to a scorer container.

### Phase 10 — AWS and Terraform
- [ ] What is in Terraform state, and why must it be remote and locked?
- [ ] How does a pod read from S3 without any access keys?
- [ ] How does GitHub Actions push to ECR without stored AWS credentials?
- [ ] Which parts of this stack cost money while idle? (Lakehouse vs EKS.)
- [ ] EMR Serverless vs local Spark: what changed in runtime, cost, and how jobs get submitted?
- [ ] What controls Athena's cost, and what did I do to keep scans small?
- [ ] What would I change first to make this production-grade, and what would it cost?

---

## Drill log
| Date | Phase | What we broke | What I predicted | What happened | What caught it | Lesson |
|---|---|---|---|---|---|---|
| 2026-11-17 | 0 | (unplanned) Postgres init script committed without the executable bit | `make up` comes up clean first try | Postgres exited 126 ("bad interpreter: Permission denied") after initdb had already run, so a plain retry would have skipped the init script and left no service databases | `depends_on: service_healthy` stopped every other service; `docker logs` showed the cause | Init scripts run only on an empty volume: fix, then `make clean`. Check `git ls-files -s` shows `100755` for scripts |
| 2026-11-28 | S1 | Renamed `VersionInfo.version` to `app_version` in store-api | Web typecheck fails | First the Python schema-staleness test failed; after `make api-client`, tsc pointed at `api-status.tsx(18,73)` | `test_committed_openapi_schema_matches_the_code`, then `pnpm typecheck` | Generated types turn a silent runtime bug (`vundefined`) into a compile error with file and line |
| 2026-11-28 | S1 | CSRF attack: auto-submitting form on `localhost:8099` posting to our logout | (asked about the token-only case) | Browser sent the victim's cookie (ports don't make a site); store-api refused it, 403 `Cross-site request refused.`; victim stayed logged in | Fetch-Metadata layer (`Sec-Fetch-Site: same-site`) | SameSite=Lax is per site, not per origin. A first attempt from Mailpit's page "passed" only because Mailpit's own CSP blocked the request: check *what* stopped an attack |
| 2026-11-28 | S1 | Stopped Redis under a running store-api | Fail open; `/readyz` stays green | Login answered normally, `/readyz` 200, `ratelimit_unavailable_total` 3, warning logged | The metric and the log | Fail open is only acceptable if it's visible: it needs an alert (Phase 7) |
| 2026-12-01 | S1 | Re-added `/api/auth/logout` to the web client's `TOKEN_EXEMPT_PATHS` (the PR 2 bug) | (skipped) | 3 of 6 Vitest tests failed: token on logout, one fetch for concurrent requests, cache reset on session change. The other 3 never touch the logout token | `apps/web/src/lib/api/client.test.ts` | A test proves its worth only when you watch it fail on the bug it exists for |
| 2026-12-01 | S1 | Inserted an order with total 9999 for a 4000 + 500 cart, straight into Postgres | (designed the CHECKs myself in Q2) | `ERROR: violates check constraint "orders_total_adds_up"`, row rejected | The CHECK on `orders` | Invariants the money depends on belong in the database: the last line of defense behind any checkout bug |
| 2026-12-01 | S1 | Stopped store-api while loading `/c/flowers` | (not asked) | Branded "The shop didn't load" page, footer "Store API unreachable", JSON `request_error` in web logs; but the header said "Log in" for a signed-in user | error.tsx and the new web logs; the header bug by eye | "Couldn't ask" isn't "signed out": fixed to show neither state |
| 2026-12-01 | S1 | A throwaway file in apps/web importing `stripe`, `pg`, a `drizzle-orm` subpath and `"use server"` | (not asked) | 4 lint errors pointing at ADR-0003; `@stripe/stripe-js` allowed | ESLint `no-restricted-imports` / `no-restricted-syntax` | A convention nobody enforces is a suggestion; a lint rule is a decision |
| 2026-11-28 | S1 | (unplanned) Tests reported an old session token still valid after login | Rotation broken? | DB held exactly 1 session; the httpx jar was sending two `spool_session` cookies | A probe test counting rows and listing the jar | Prove a security bug at the source of truth (the DB) before fixing the app |
| 2026-11-23 | S1 | (unplanned) `brew upgrade` moved uv 0.13.8 to 0.13.9 | Expected nothing to break | Every `uv` command failed: `[tool.uv] required-version` is `==0.13.8`, so `make check`, pre-commit and `git commit` all stopped | uv's own version check, the first command run after the upgrade | Exact tool pins turn a silent drift into a loud failure. Bump deliberately in a PR (pyproject, Dockerfile uv image, ADR-0001) and `brew pin uv` so Homebrew can't move it |
| 2026-11-23 | S1 | (experiment) Built `web` with `STORE_API_URL=build-time-host`, ran it with a different value | Not asked | The `next.config` rewrite still proxied to `build-time-host` (`ENOTFOUND`): the destination is written into `routes-manifest.json` at build. With `src/proxy.ts` the runtime value won | Reading `.next/routes-manifest.json`; the server log | Test config assumptions with a build/run split before relying on them. Also: track the PID of a server you start, a stale one on the same port faked two results |
| 2026-11-23 | S1 | (unplanned) `pnpm install` segfaulted (exit 139) on every web image build, never in `docker run` | (not predicted) | A network blip during the first build truncated pnpm 12's native binary download; the `npm install -g` layer exited 0, so BuildKit cached it. `--no-cache` rebuild worked | Bisecting with a throwaway Dockerfile, then `--no-cache` | BuildKit caches any `RUN` that exits 0. Verify a download in the same layer (`&& pnpm --version`) so a bad one is never cached |
| 2026-11-19 | S1 | Stopped Postgres under a running `store-api` (`docker stop spool-postgres-1`) | Didn't know what the probes return; expected Docker to restart the container | `/healthz` 200, `/readyz` 503 `reason=database`; after 15 failed checks (~30 s) Docker marked it `unhealthy` but restarted nothing (0 restarts, no restart policy). Postgres back: `/readyz` 200 and `healthy` again with no restart | `readiness_check_failed` warnings in the JSON logs; `docker inspect` Health.Status | Docker/Compose only *report* health; restart policies react to exits. In k8s, failing liveness = restart, failing readiness = no traffic. Never put a dependency check in liveness |
| 2026-11-17 | 0 | (unplanned) MLflow 3.18 under a 1 GB memory cap | (not predicted) | Healthy for ~10 s, then exit 137, `OOMKilled=true`: GenAI background job runners started after startup | `docker inspect` State.OOMKilled | Exit 137 = SIGKILL, usually OOM. Turn off what you don't use (`MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false`) before raising the cap |
| 2026-12-06 | S2 | Pushed a commit straight to `main` after creating the "protect main" ruleset | (not asked) | Rejected with GH013: "Changes must be made through a pull request", "4 of 4 required status checks are expected"; `main` unchanged | The GitHub ruleset | Test a guard by trying to break it, the same day you add it. The first try failed locally instead: zsh read `$sha:r` as a filename modifier, so brace shell variables before a colon |
| 2026-12-15 | S2 | Same `Idempotency-Key` on `/pay` twice; the same webhook twice; then moved the key lookup back below the `pending_payment` check | Retry gets the first answer, one charge (traced the lock wait myself) | One charge (`confirm_calls == 1`), one payment, identical answer; the duplicate webhook was acknowledged and stored once. With the lookup moved, the retry got 409 `order_not_payable` instead of the saved answer | `test_the_same_key_twice_charges_once_and_answers_the_same` and `test_a_decline_is_replayed_too` failed; `test_a_signed_event_is_stored_once` covers the webhook | Order matters: by the time a retry holds the order lock, the first request has committed, so only the saved answer is right. Look it up after the lock, before the status check |
| 2026-12-26 | S2 | Replaced the commit that saves the `pending` payment before the charge with a flush (ADR-0015) | (not asked) | 3 tests failed: provider down (no pending row left), lost answer then another card (the retry's card was recorded, not the charged one), and the webhook settling a lost answer (no row to find) | `test_store_api_pay.py`, `test_store_api_webhooks.py` | The commit is the whole point: without it the saved row disappears with the 503's rollback. The provider-side idempotency key alone hid most of the damage, only the webhook test exposed it fully |
| 2026-12-26 | S2 | (experiment) Real sandbox: confirmed one PaymentIntent with a second card after success, after a decline, and during unfinished 3D Secure | Assumed the 3D Secure case is refused like a success | After success: refused (`payment_intent_unexpected_state`), not charged. After decline: the new card pays. During 3D Secure: the new card replaces it and is charged. Also: one idempotency key with different metadata is refused | `make stripe-check` (10 sandbox tests) | Check provider behavior against the real sandbox before writing the fake: my fake had the 3D Secure case wrong, and fakes are only useful while they match |
| 2026-12-26 | S2 | Allowed `paid -> declined` in `orders.ALLOWED_FROM` | (not asked) | 3 tests failed: the hand-written list of intended moves, the `[paid-declined]` case of the 27, and the webhook test `test_a_late_failure_does_not_undo_a_payment` | `test_store_api_order_states.py`, `test_store_api_webhooks.py` | Writing the intended moves out a second time turns a one-line state-machine change into a deliberate two-place change. The webhook test shows why it matters: a late failure event would undo a real payment |
| 2026-12-26 | S2 | Removed the confirmation-email insert from `orders.settle`, ran pytest and Playwright | Both fail; Playwright times out waiting for the email | pytest: 6 of 7 email tests failed (the "declined sends nothing" one passed: nothing is still nothing). Playwright: both tests got through sign-up, payment and "Thank you", then failed after 15 s: expected one subject, got `[]` | The Mailpit check at the end of each e2e test; the pytest email tests | A missing side effect is invisible on the page: the customer sees "Thank you" either way. A test that only checks the screen would pass; assert the effect (the email), not just the UI. And a test asserting absence passes when the feature is gone |
| 2026-12-26 | S2 | Stopped Mailpit, paid an order in the browser ($63, 4242), started Mailpit a minute later | The payment still goes through; the email arrives once Mailpit is back | Paid and queued at once. 5 sends failed (`gaierror`: a stopped container's name no longer resolves) at 2, 4, 8, 16, 32 s. Mailpit back at 08:45:51; sent at 08:46:16 on attempt 6, the next scheduled retry, not immediately | The `emails` row (status, attempts, `send_after`, `last_error`) and `email_send_failed` worker logs | Queuing decouples the payment from the mail server. Recovery waits for the backoff: after a long outage, up to 10 minutes. Real errors differ from the guessed ones (DNS, not "connection refused") |
| 2026-12-26 | S2 | Stopped Redis, made 12 `/pay` attempts as one customer (limit 10/hour), started Redis, made one more | (skipped) | Attempts 1-10 declined, 11-12 got 429 from the in-memory fallback (`fallback: "local"` in the logs, `ratelimit_unavailable_total` 33). **Attempt 13, after Redis came back, was allowed:** Redis had never seen the 10, so its counters restarted at 1. Fixed: once Redis is back, the hits counted in memory still count until their window ends; re-run: 429 straight away | The drill itself (the tests only covered Redis down, not Redis coming back) | A fallback has two edges: going down and coming back. Test the recovery too; that's where the budget quietly reset |
| 2026-12-26 | S2 | The web's retry after a lost payment answer: "Place order" with a card that is charged but never answered, then "Place order" again (fake provider, running stack) | (not asked: found by tracing which paths cancel orders) | Two orders: the first `canceled` with a charged payment, the second `paid`. A double charge, and the first charge's webhook would be stored as `failed` | Tracing, then a repro script; now a Playwright test that fails on the old code (thank-you page shows a second order) | ADR-0015's safe retry only worked on the same order, and the web never retries on the same order. Tests that call the API directly miss what the UI actually does; assert the effect (which order was charged), not the page |
| 2026-12-26 | S2 | Typed into `/signup` the moment its HTML arrived, before React hydrated | (not asked: CI e2e failed on #70 with Email empty, Password filled) | 5 of 5 lost the typed email: the `<Suspense>` fallback form was swapped for a new one on hydration | The CI e2e job, on a cold server; reproduced locally with `waitUntil: "commit"` | A "flaky" test was a real bug: anyone fast (or a password manager) lost their input. Read the failure snapshot before rerunning |
| 2026-12-27 | S3 | Allowed `shipped -> canceled` in the shipment state machine | (not asked) | Exactly 2 of 40 tests failed: the hand-typed table no longer matched, and the refused pair went through | `test_store_api_shipment_states.py` | Type the design a second time in the test. A test built from the code's own table compares it with itself and passes whatever the table says |
| 2026-12-27 | S3 | Ran the fulfillment worker a year late, then stamped moves with the worker's time instead of the due time | (not asked) | Late: the same ship and delivery dates as on time. Stamped with the worker's time: 3 tests failed, dates a year off | `test_store_api_fulfillment.py` (a clock the test moves) | Event time and processing time are different columns of truth. Downtime must not change the history a model learns from (ADR-0020) |
| 2026-12-28 | S4 | Deleted the row lock from `reserve`, then moved it after the read: two orders for $40 at once on a $50 card | (not sure of the expected values; walked through them first) | Both versions: both orders reserved, balance -$30, on every run | `test_store_api_gift_card_reservation.py` (two real transactions started by a barrier) | A lock only protects what is read after it. A lock in the wrong place looks right in review and fails exactly like no lock, so the race needs a test |
| 2026-12-28 | S4 | The mail server accepted a gift card email but the worker never heard back | (not asked) | A second email went out with a new code; only the newest code works | `test_store_api_gift_cards.py` | At-least-once delivery is harmless only if repeats are identical. These aren't, so each needs its own Message-ID or a mail client may hide the one that works |
| 2026-12-30 | S4 | Let two checkouts that both hold money on one gift card start over at the same moment, with `reserve` as it was (`FOR UPDATE`) | (not asked) | `deadlock detected`: each had shared the card's row through the foreign key check of its release entry, and each then waited for the other | A test with an `asyncio.Barrier` between the release and the reserve | A foreign key check is a lock. Take the weakest lock that does the job: `FOR NO KEY UPDATE` |
| 2026-12-30 | S4 | Deleted the row lock from `reserve` again, now with a crowd: 10 shoppers, each with their own store-api, checking out with one $50 code at the same moment; then a messy version with declines, payments and the worker ending abandoned orders | (skipped) | At once, 5 runs: 6 to 10 orders got the full $50, balance down to -$450, and the database accepted every row. Messy, 7 runs: always below zero at some point; in the 4 where I looked at the end result, 3 really paid out $60 or $70 from the $50 card and one ended at exactly $0. With the lock back: one order placed, nine refused, never below zero | `test_store_api_gift_card_crowd.py` (the lowest running balance, not only the last one), plus 2 older race tests | The balance check in the code was still there and didn't help: everyone read $50 before anyone's hold was committed. A CHECK sees one row, not a sum of rows, so the lock is the only guard. Check the invariant at every step: one broken run looked perfect at the end |
| 2026-12-31 | S4 | (unplanned) The crowd test from the drill, green 8 of 8 locally and on its own PR, failed on the next PR's CI: "stuck with 3000 spent" | (not asked) | The test's worker canceled every unpaid order each 0.05 s, so on a slower machine it won the race against almost every payment. After 10 lost races the per-device payment limit (429) stopped each shopper for good | CI. Reproduced on `main` too with 0.15 s between placing and paying, so not the new code | A concurrency test needs a guarantee that it finishes, not just good odds: the worker now backs off. Reproduce with a delay in the suspected gap before touching the test, and never just rerun CI |
| 2026-12-31 | S5 | (experiment) Sent 300 messages dated 300 days ago to two Kafka topics with 7 days retention: one with Kafka's default timestamps, one with `LogAppendTime` | (not asked) | Default: all 300 deleted within 3 minutes, no error anywhere, the producer was told they were stored. `LogAppendTime`: all kept | Comparing the oldest offset with the next one; the broker's log said "due to log retention time breach" | Retention goes by the message's timestamp, not by its age in Kafka. Replaying simulated or historical time needs arrival-time stamps, with the event's own time inside the payload |
| 2027-01-01 | S5 | Stopped Kafka under the running store, checked out three orders, started Kafka 30 s later | Checkouts work, backlog grows; after the restart every event arrives once ("it's not too high of traffic") | All 3 checkouts fine. 12 events waited (`store_outbox_unpublished` 12, oldest 20 s); each batch failed after the 10 s delivery timeout and stayed unmarked. 4 s after Kafka came back the backlog was 0: 12 of 12 arrived, 0 missing, 0 duplicated (topic: 132 messages, 132 distinct ids) | The relay's metrics, `relay_delivery_failed` warnings, the outbox table vs the topic by `event_id` | Prediction right, reason wrong: duplicates don't depend on traffic. They appear only if the relay dies after Kafka confirmed but before it commits `published_at`. A clean outage gives none; a crash mid-batch would. Alert on the oldest event's age, not the count |

---

## Interview bank
Questions worth keeping, with my own short answers. Add the system-design ones too
("design a fraud detection system", "how would you detect model drift").

| Question | My answer in two or three lines | Where it lives in the repo |
|---|---|---|
| I pinned my direct dependencies exactly. Why do I still need a lockfile? | Exact pins cover only direct deps (4 here); their own deps (19 more) still float on ranges and change over time. The lockfile pins the whole tree with hashes, so every machine and every rerun of an old commit gets the same environment. | `pyproject.toml`, `uv.lock` |
| Why is Spark pinned to an older version than the newest release? | Iceberg ships one connector jar per Spark minor version and only for versions it supports; Iceberg 1.12 stops at Spark 4.1. The slowest-moving piece sets the version. Before bumping: Iceberg runtime exists, PySpark bumped in the same PR, EMR supports it. | `docs/adr/0001-stack-and-pinned-versions.md` |
| How do you stop a stale lockfile reaching `main`? | Two layers: a pre-commit hook (`uv lock --check`) blocks the commit locally, and CI's `uv sync --locked` fails the PR. The hook is fast but skippable; CI is the one nobody can skip. | `.pre-commit-config.yaml`, `.github/workflows/ci.yml` |
| Why can ruff and mypy cache by file, but pytest can't skip tests? | Lint and type results depend only on source, so unchanged input means unchanged output. A test's result depends on the code it calls, data, env and time, so pytest only remembers last failures (`--lf`). | `.ruff_cache`, `.mypy_cache`, `.pytest_cache` |
| Liveness vs readiness probe? | Liveness asks "should you be killed?" (failing it restarts the container); readiness asks "should you get traffic?" (failing it removes the pod from the Service). Dependency checks go in readiness only, or one database blip restarts the whole fleet. | `apps/store_api/src/store_api/health.py` |
| New code starts before its migration ran. What happens? | `/readyz` compares the database's Alembic revision with the head this build expects and returns 503 `reason=migrations`; the pod gets no traffic but isn't restarted. When the migrate job finishes, the next probe passes. Without it: 500s on the first query against the new table. | `health.py`, `store-api-migrate` in `compose.yaml` |
| Why run migrations as a separate job, not at app startup? | With several replicas, each would try to migrate at once and race. One one-shot job (Compose service now, k8s Job later) migrates, then the API starts. | `apps/store_api/src/store_api/migrate.py` |
| Sessions or JWTs for the store? | Server-side sessions: during account takeover we must kill the attacker's login on the next request; with sessions that's one row delete. A JWT stays valid until `exp`, and a denylist rebuilds sessions with extra steps. One backend, so JWT's main benefit (verify without a shared store) buys nothing. | `docs/adr/0002-server-side-sessions-not-jwts.md` |
| Why label metrics by route template and not raw path? | Each unique label set is a new time series. Raw paths with IDs are unbounded: Prometheus memory and query time blow up, and the app's own `prometheus_client` registry grows forever too. | `apps/store_api/src/store_api/observability.py` |
| Why no business logic in Next.js? | One write path: every order passes the risk check and writes its outbox event in one transaction, and the simulator hits exactly the code real users hit. Server actions aren't a stable public API, and the event contracts are Python. | `docs/adr/0003-nextjs-frontend-only.md` |
| Rewrite vs proxy for the same-origin API in Next.js? | Rewrite destinations are frozen at `next build`, so the image carries one API address: `localhost` inside a container is the container itself, and each environment needs its own build. `proxy.ts` reads `STORE_API_URL` per request: build once, promote the same image. | `apps/web/src/proxy.ts`, ADR-0003 |
| Should the web app's readiness check the API? | No. Readiness covers only what this service needs to answer; web renders without the API and shows it as down. If it depended on the API, an API outage would pull every web pod and turn a degraded site into a total outage. store-api, by contrast, can't work without Postgres, so Postgres is in its readiness. | `apps/web/src/app/healthz/route.ts`, `apps/store_api/src/store_api/health.py` |
| Why can a Docker build keep failing after the network is back? | BuildKit caches any layer whose `RUN` exits 0, whether or not the output works. A truncated download that exits 0 is reused forever. Verify downloads in the same `RUN` so a bad one fails and isn't cached. | `apps/web/Dockerfile` |
| Why are store-api's public routes under `/api` but probes and `/metrics` at the root? | The web proxy forwards only `/api/*`, so internal endpoints can never be reached from the internet through it; they stay for the orchestrator and Prometheus. | `apps/store_api/src/store_api/api.py` |
| Why pin uv itself exactly, not just the packages? | uv writes `uv.lock`; different uv versions can resolve or format it differently, so `uv lock --check` could pass locally and fail in CI, or churn the lockfile. CI reads the same pin (`setup-uv` with `version-file`). Cost: tool upgrades become deliberate PRs. | `pyproject.toml` `[tool.uv]`, ADR-0001 |
| Why generate API types from OpenAPI instead of writing them by hand? | Hand-written types are trusted blindly: rename a field in the API and the build stays green while the page shows `undefined`. Generated types plus a staleness check make that a compile error pointing at the exact line. | `make api-client`, `apps/web/src/lib/api/` |
| Why verify against a dummy hash when the email doesn't exist? | Otherwise unknown emails answer in ~1 ms and real ones in ~15 ms (argon2): timing reveals which emails are customers, a target list for stuffing and phishing. Same body is not enough; same time is needed too. | `apps/store_api/src/store_api/passwords.py` |
| Why isn't SameSite=Lax enough against CSRF? | A site is scheme + registrable domain; ports and subdomains don't count, so a page on another port or subdomain is same-site and the cookie is sent. Add a token (unforgeable by other pages) and/or reject `Sec-Fetch-Site: cross-site|same-site`. | ADR-0004, `csrf.py` |
| Rate limiter's store is down: fail open or closed? | Here open: closed turns a Redis blip into a login outage, while argon2 still slows guessing for that window. Only acceptable if visible (metric + alert). And the optional dependency stays out of readiness. | ADR-0005, `ratelimit.py` |
| Which `X-Forwarded-For` entry is the client IP? | The rightmost one appended by a proxy you control (count trusted hops from the right). Everything to the left was sent by the client. Check what your proxy does: Next.js only fills the header when absent. | `net.py`, ADR-0005 |
| Why INCR and EXPIRE in one MULTI? | A crash between them leaves a counter with no TTL: once over the limit, the user is locked out forever, and `volatile-ttl` can never evict it. MULTI applies both or neither. | `ratelimit.py` |
| Why not argon2-cffi's default parameters? | 64 MiB per hash; a burst of 4 logins would OOM a 256 MB container. OWASP minimum (19 MiB, t=2, p=1) still makes GPU cracking expensive. Security parameters must fit the resource limits. | `passwords.py` |
| CI that reports vs CI that is enforced? | A workflow only sets a status on the PR. Branch protection with a required check is what blocks the merge. On a free private repo you get the first, not the second. | `.github/workflows/ci.yml`; protection deferred to Phase 12 |
| Why store an HMAC of the email in `login_events`, not the email or its SHA-256? | Failed logins for unknown emails have no `user_id`, and credential stuffing is exactly "one device/IP, many distinct emails", so we need a stable per-email value. Raw emails are PII; SHA-256 of an email is reversible with a public list of emails (dictionary attack). HMAC needs our key too. | `hashing.py`, `models.py` `LoginEvent` |
| Why commit the failed-login row before raising the 401? | The request's DB session rolls back if nothing commits, so failures would vanish and only successes be recorded: wrong-password streaks and stuffing would be invisible. Failures are the fraud signal. | `auth.py` `login` |
| Why do event times come from an injected Clock and not the database's `now()`? | The simulator backfills ~400 days in minutes. With `now()`, every row lands in the same 20 real minutes: feature windows, point-in-time joins, time splits and label delays all break. Session expiry is operational and stays on DB time. | ADR-0006, `clock.py` |
| No readiness probe: what breaks in a rolling deploy? | A pod counts as ready the moment its container starts: traffic hits it before the app listens or the DB pool is up (errors on every deploy), and the rollout replaces old pods immediately, so a broken version (no DB, migrations not run) replaces every working pod. Readiness is the rollout's brake. | `health.py`; Phase 9 manifests |
| Why re-import the module in each frontend test instead of importing once? | openapi-fetch captures `globalThis.fetch` when `createClient` runs at import, so stubbing fetch later changes nothing; and the CSRF token cache is module state that would leak between tests. `vi.resetModules()` + dynamic `import()` gives each test a fresh client. | `apps/web/src/lib/api/client.test.ts` |
| Why does FastAPI's default 422 need replacing in a store? | It returns the submitted value as `input`, so a rejected signup gets its password back in the response (and in any log of responses). Ours says only which field and why, in the same `{"error": ...}` shape as every other error. | `errors.py` |
| Why a separate endpoint for "who is signed in" instead of `/me`? | `/me` answers 401 when signed out, so every anonymous page view counted as an auth failure in metrics, hiding a real credential-stuffing spike. `/session` always answers 200 with `user: null`. | `auth.py` `/session` |
| How do you get request metrics from Next.js when it has no after-request hook? | It traces every request with OpenTelemetry; with a context manager the root span ends with status, duration and route template. A span processor turns that into a log line and Prometheus metrics in-process. | ADR-0008, `src/observability/` |
| Why serve metrics on their own port? | The app port faces the internet: `/metrics` there leaks traffic, errors and memory to anyone and is an expensive endpoint to hammer. Internal port for Prometheus only. | ADR-0008 |
| Why keep catalog fetches inside `<Suspense>` under cacheComponents? | The shell prerenders at build and data streams at request time, so `next build` never needs the API (it isn't reachable in the Docker build). Cost: `notFound()` after streaming starts is a soft 404 (200 + noindex). | `app/c/[category]/page.tsx` |
| Seed data: migration or command? | Migrations are schema history replayed on every fresh database; content changes often. An idempotent upsert-by-slug command re-runs safely and deactivates instead of deleting, since orders reference products. | `seed.py` |
| Why did CI take 5-7 minutes for the web image, and what did we change? | arm64 `next build` under QEMU on an amd64 runner took 127 s vs 25 s native. PRs now build amd64 only; main builds both, and the Mac builds arm64 natively. Measure before fixing: the first guess (lockfile cache) was wrong. | ADR-0007 |
| Orders: which money rules does the database enforce? | Non-negative amounts, `total = subtotal + shipping - discount`, `gift_card + card_amount = total`, `discount <= subtotal`. A checkout bug fails its insert instead of charging a wrong amount. | `models.py` `Order` |
| Why enforce "one open cart per user" with a partial unique index instead of checking in the app? | Two concurrent requests both SELECT, both see no cart, both INSERT: an app check races. The database sees both inserts, so a unique index `WHERE status = 'open'` rejects the second; the app catches it and re-reads. Partial, because closed carts stay as history. | `carts_one_open_per_user` in the carts migration, `test_store_api_carts.py` |
| What does `NULLS NOT DISTINCT` change in a unique constraint? | By default NULLs never compare equal, so two lines with the same product and NULL personalization would both be allowed. With it, they collide, so `ON CONFLICT ... DO UPDATE` bumps the quantity instead of adding a duplicate line. | `cart_items_one_line_per_variant` |
| "One paid order per cart": why does a partial unique index on `paid` not prevent a double charge? | The index fires when the order is marked paid, which is after Stripe already took the money: it detects, it doesn't prevent. Counting every non-failed status as "live" refuses the second checkout before any payment starts. | `orders_one_live_per_cart`, ADR-0011 |
| `INSERT ... ON CONFLICT` against a partial unique index: what's the catch? | Postgres must prove the statement's `WHERE` implies the index predicate, so it has to be literal SQL (`status = 'open'`), not a bound parameter, or it finds "no matching constraint". | `cart_api._open_cart` |
| Why does PATCH on a missing cart line return 404 but DELETE return 200? | Setting a quantity on nothing can't succeed, so it's an error. Removing something already gone has the desired end state, so DELETE is idempotent: a double click or a retry after a timeout must not show an error. | `cart_api.update_item`, `remove_item` |
| Why does every bad promo code get the same error, and why rate-limit failures? | Codes are worth money: distinct answers ("expired" vs "unknown") tell a guesser which codes exist. One answer plus a per-IP failure limit turns enumeration into a slow, visible attack. | `cart_api.apply_promo` |
| Why does an order copy the address and prices instead of referencing them? | An order is a record of what happened. A reference follows later changes: a deleted address, a new price. The snapshot (`shipments`, `order_items.unit_price_cents`) keeps what was charged and where it went; fraud features and disputes need the history as it was. | `checkout_api.py`, `models.Shipment` |
| How do you stop checkout charging a total the customer never saw? | The server computes every number, but the client sends the total it was quoted. If they differ (price change, promo ran out), refuse with 409 and re-quote. Same pricing function for quote and checkout, so they can't drift. | `checkout_api.checkout` |
| `/pay` arrives twice: how do you charge once? | Layers. The order row is locked (`FOR UPDATE`) while the provider is called, so the second request waits and then finds the order no longer `pending_payment` (409). `payments.order_id` is unique in the database. Stripe gets the idempotency key `order-{id}`, so a retry after a timeout finds the same PaymentIntent. The `Idempotency-Key` header (mine) turns the 409 into a replay of the first answer. | `orders_api.pay`, `stripe_provider.py` |
| Why show the same message for every card decline? | Card testers sort stolen cards by the decline reason: `insufficient_funds` means the card is real and live. Store the reason (`payments.decline_code`) for fraud features and support; show only "Your card was declined." | `orders_api._MESSAGES` |
| Why turn off Stripe's Link wallet in a fraud project? | Link pays from a saved wallet (card, bank, Klarna), so the payment's card brand, country and fingerprint describe the wallet's funding source, not the card typed on our page. Features built on "this card" would mix two meanings. Cards only, on both the Payment Element and the PaymentIntent. | `payment-step.tsx`, `stripe_provider.py` |
| How does the browser get the Stripe publishable key? | From the API at runtime (`GET /api/payments/config`), not baked into the web build: one image works with any account, and a wrong key is a config change, not a rebuild. Publishable keys are public by design; the secret key never leaves store-api. | `orders_api.payments_config` |
| How do you handle a payment provider's webhooks safely? | Verify the signature over the raw body *and* its timestamp (a replay window; stripe-python skips it unless you pass a tolerance). Store by event ID so at-least-once delivery is applied once. Answer 200 fast and process in a worker, decided from our own state, never from event order. | `webhooks_api.py`, `worker.py`, `payment_events.py` |
| Why `FOR UPDATE SKIP LOCKED` for a job queue in Postgres? | Each worker locks the row it takes; others skip it instead of waiting, so workers scale without double-processing and without a separate queue system. One event per transaction keeps a bad event from blocking the rest. | `worker.process_next` |
| Webhooks were down and events were missed: how do you recover? | The provider keeps every event: resend it (`stripe events resend evt_...`). Safe only because handling is idempotent: stored by event ID, applied from our own state, so a replay of something already applied changes nothing. (Did it for real: a $366 3DS order paid on Stripe, stuck in `requires_action` here.) | `payment_events.py` |
| The browser needs to know when a webhook settled the order: push or poll? | Poll, bounded: `GET /orders/{id}` every 2 s for a minute, then "your bank is slow". The answer usually lands in seconds; push (SSE, websockets) adds a connection type to run for one screen. Bound it, or an abandoned tab polls forever. | `checkout-view.tsx` |
| Where does an `Idempotency-Key` lookup go, and what do you save? | After the row lock, before the business check: a concurrent retry waits on the lock, then sees the first request's committed answer instead of a "not payable" error. Save it in the same transaction as the payment, scoped to the user, with a hash of the request (same key, different body: 409) and a TTL. Save only 200s (a decline is still an answer); errors like a 503 are not saved, so the retry really retries. | `orders_api.pay`, `models.IdempotencyKey` |
| How do you send a confirmation email reliably when the order is in Postgres? | Insert an "email owed" row in the same transaction that marks the order paid; a worker sends it and marks it sent, retrying with backoff. Sending inline after the commit loses the email if SMTP is down or the process crashes; sending before the commit can confirm an order that rolled back. Delivery is at least once (crash after send, before commit), so keep the Message-ID stable. | `orders.settle`, `worker.send_next_email`, ADR-0013 |
| End-to-end tests against a payment provider: real sandbox or a fake? | Fake in CI: deterministic, no secrets, no failures from someone else's servers or markup changes. The cost is that your real provider's browser code isn't covered, so cover it elsewhere (sandbox checks of the server side, manual card tests when that code changes) and keep the fake behaving like the real API at your boundary. | ADR-0014, `apps/web/e2e/` |
| A payment call times out and the customer retries with another card. How do you avoid both a double charge and a stuck order? | One PaymentIntent per order, created and saved before any card is confirmed (idempotency key per order). The retry confirms the same intent: if the first card already succeeded, the provider says so and you mark the order paid. A key per attempt risks a double charge; a key per order with the card in it gets stuck on an idempotency error. | ADR-0015 |
| Your rate limiter lives in Redis. Redis goes down: do payment limits fail open or closed? | Neither: fall back to counters in each API process. Sales go on and card testers are still slowed; the cost is a limit up to N times looser with N replicas. When Redis is back, keep counting the outage's hits until their window ends, or the budget quietly resets. | `ratelimit.py`, ADR-0016 |
| The answer to a payment is lost, and your UI's retry creates a new order. How do you avoid charging twice? | Before replacing the unpaid order, cancel its PaymentIntent at the provider. Cancel is atomic: once it succeeds the intent can never be charged; if the intent already succeeded, the provider refuses and you mark the order paid instead. Reading the status first and deciding is a race. | `orders.cancel_unpaid_order`, ADR-0017 |
| A customer adds items to their cart after checkout created the order. What happens when they pay? | Rule: a live order always matches its cart, so any cart change cancels the unpaid order (through the same provider cancel) and they check out again. Every path locks cart then order, so a checkout and a payment can't deadlock. | `cart_api._before_change`, ADR-0018 |
| How do you test a state machine? | Write the allowed moves as data and keep the check pure. The test types the design again by hand and compares, then generates every other pair and asserts it is refused, staying in place included. No clock, no database: who moves and when is the caller's job. | `shipments.py`, `test_store_api_shipment_states.py` |
| A background job that should have run on Monday runs on Sunday. Which time goes in the data? | The due time, when the process is simulated or scheduled: history must not depend on downtime or replay speed. Keep the processing time too (logs, later the event), and expect late rows downstream. With a real carrier, the time comes from the carrier's scan. | `fulfillment.py`, ADR-0020 |
| Two orders use the same gift card at the same moment. How do you stop them spending the same money? | Lock the card's row, then read the balance, check it and write the hold, in one transaction. The second order waits and then reads a balance that has the first hold in it. Lock the card and not the ledger rows: the danger is a new row, and you can't lock a row that doesn't exist yet. | `gift_card_ledger.reserve` |
| Two transactions deadlock on a row that neither of them updates. How? | A foreign key. Inserting a child row makes Postgres share-lock the parent (`FOR KEY SHARE`), which conflicts with `FOR UPDATE`. Two transactions each insert a ledger entry, then each want `FOR UPDATE` on the card, and wait for each other. `FOR NO KEY UPDATE` still makes the two lockers take turns, but gets along with foreign key checks. | `gift_card_ledger.reserve`, ADR-0023 |
| When do you reserve stored value in a checkout: when the code is typed, or when the order is placed? | When it is placed, in the order's transaction. Until then only show what it would cover, send that number back with the order, and refuse if it changed. Reserving earlier locks money for everyone who leaves the page. | `checkout_api.py`, ADR-0023 |
| You rate-limit wrong gift card codes on a balance page. What does that miss? | Someone with a list of stolen codes: every one is right, so nothing counts, and the page tells them which cards still have money. Count every check per device and IP. Give checkout its own limit on wrong codes only, so a customer who checks often can still pay. | `gift_cards_api.py`, `redemption.find_card` |
| A customer closes the tab in the middle of 3D Secure. What happens to the order? | Nothing tells you, so every order gets a deadline at checkout and the worker ends it after that: cancel the payment at the provider first, then give back gift card money and promo use. If the provider says it was charged after all, mark it paid, which also repairs a webhook that never came. If the provider is down, change nothing and retry later, without giving up. | `abandoned.py` |
| Your worker finds a job and locks it with one `SELECT ... FOR UPDATE SKIP LOCKED` that joins two tables. What can still go wrong? | The lock covers only the table it names. The other table's row is as old as the statement's snapshot: an order can be paid between that and the lock. Read it again once you hold the lock, and act on the second read. | `abandoned.end_next_abandoned_order` |
| Ledger or balance column for stored value? | A ledger: the balance is the sum of signed, append-only entries, so it keeps the full history and a wrong balance can be explained. The cost: no CHECK can keep a sum above zero, so writes need a lock, and very long ledgers need snapshots. | ADR-0022 |
| How do you email a gift card code weeks after payment if you only store its hash? | Make the code when the email is sent and keep only its hash. No spendable code ever sits in the database. The cost: a resend has a new code, so the newest email is the one that works. | `gift_cards.py`, ADR-0021 |
| You void a stolen gift card while $30 of it is on hold for an unpaid order. What can go wrong? | The order is abandoned, the hold ends, and the $30 is back on a card everyone thinks is dead. Mark the card, and void whatever is given back to it. Canceling the order instead means canceling a payment at Stripe, which can fail. The cost of the mark: someone already at checkout can finish that one order. | `gift_card_ledger.release`, ADR-0024 |
| A void and a release run at the same moment, each on its own data. How do you make sure neither misses the other? | The one that comes second must wait, then look. The release writes its entry first: the foreign key check shares the card's row, so it waits for a void that holds `FOR UPDATE`. Only then does it read the voided mark. Looking first and writing after would miss it. | `gift_card_ledger.release` |
| Stripe sends `charge.dispute.created`. Do you take the gift card back? | Look at the dispute's status first: the same event is sent for an inquiry, where the bank only asks and no money moves. And expect it out of order: it can come before the payment is recorded (wait and retry) and before the payment's own success event (not a contradiction). Test the event's shape against the real sandbox. | `payment_events.py` |
| How does the store publish events without losing one when Kafka is down, and what does it cost? | The change and its event are written in one Postgres transaction (outbox). A separate relay sends unsent rows and marks them only after Kafka confirms, so a Kafka outage only delays events. Cost: a crash between confirm and mark resends, so delivery is at-least-once and consumers dedupe on `event_id`. | `outbox.py`, `relay.py`, ADR-0026 |

---

## Stories
Short notes for "tell me about a time" questions. Each one: situation, what I did, result, what
I'd do differently. Good sources: a drill that surprised me, a bug that took a whole session, an
ADR I changed my mind on.

- **A build that kept segfaulting (2026-11-23).** The web image's `pnpm install` crashed on every
  build but worked in `docker run`. Bisected with a throwaway Dockerfile: install, cache mount and
  lockfile were all fine. Cause: a network blip during the first build truncated pnpm's binary
  download, and BuildKit cached the layer because the install still exited 0. Fixed with a
  no-cache rebuild; prevented by verifying the binary in the same layer. Lesson: when "the same
  thing" behaves differently, list every difference and test them one at a time.
- **An attack test that passed for the wrong reason (2026-11-28).** To prove CSRF protection, a
  forged logout from Mailpit's page was blocked and the victim stayed logged in. The store-api
  logs showed the request never arrived: Mailpit's own Content Security Policy had stopped it in
  the browser. Built a plain attacker page instead; the request then reached store-api with the
  victim's cookie and was refused by our check. Lesson: a passing security test must show which
  control stopped the attack.
