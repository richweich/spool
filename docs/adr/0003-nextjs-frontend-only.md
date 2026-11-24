# ADR-0003: Next.js is frontend-only; all business logic in FastAPI

- **Status:** Accepted
- **Date:** 2026-11-19
- **Phase:** S1 - Skeleton

## Context
Next.js 16 can run server code: route handlers (`app/**/route.ts`) and server actions (functions
the browser calls that run on the server). Many teams put their whole backend there: one
language, one deployable, and no API layer between UI and data.

Spool also has a Python backend, `store-api` (FastAPI), and needs things a second backend would
break:

- **Every write emits an event.** Orders, payments, logins and gift card actions write their
  event to `outbox_events` in the same database transaction (transactional outbox,
  `docs/STOREFRONT.md` §3). The worker relays them to Kafka `store.events`, which feeds PayGuard.
- **Every payment goes through the risk check** before it is confirmed.
- **The simulator drives the store through its public HTTP API**, the same one the browser uses.
  Training data is only realistic if bots and browsers run the same code.
- **The ML platform is Python.** Event contracts are pydantic models
  (`src/payguard/common/schemas.py`); online features and the decision service are Python.

## Decision
Next.js (`apps/web`) renders UI only.

- No database access, business rules, payment calls or secrets in Next.js: no route handlers or
  server actions that do work. Server components may *read* from `store-api` to render pages.
- The browser calls `/api/*` on the Next.js origin; `apps/web/src/proxy.ts` forwards it to
  `store-api`'s `/api/*` routes. `store-api` is not exposed to the browser directly, and its
  probes and `/metrics` live outside `/api`, so the proxy can't reach them.
  - *Amended 2026-11-23:* first written as a `next.config` rewrite. Rewrite destinations are
    frozen at `next build` (verified: a server started with a different `STORE_API_URL` still
    proxied to the build-time host), which would bake one API address into the image. The
    proxy reads `STORE_API_URL` per request, so one image works in Compose, kind and EKS.
- The frontend talks to the API only through a client generated from FastAPI's OpenAPI schema
  (`openapi-typescript` + `openapi-fetch`), so API changes break the frontend build, not
  production.

## Alternatives considered

**Logic in Next.js (route handlers / server actions), no Python backend.**
- Pros: one language for the store, fewer services, faster to build UI features, end-to-end types
  without a generated client.
- Cons: the event contracts, features and decision service are Python, so contracts would live in
  two languages. Kept as an option only if the ML platform were also TypeScript, which it isn't.

**Split: some logic in Next.js, some in FastAPI.**
- Every rule (price checks, risk check, outbox write) exists in two places and drifts; sooner or
  later one path skips the fraud check or forgets its event. Two services hold database and
  Stripe secrets.
- Server actions are not a stable public API (their endpoints are build-generated IDs), so the
  simulator would exercise different code than real users. Rejected.

**Browser calls `store-api` directly (no rewrite), on its own origin.**
- Needs CORS, and the session cookie (ADR-0002) becomes cross-site, so `SameSite=Lax` no longer
  sends it; `SameSite=None` weakens the CSRF defense. Exposes the backend's address. Rejected.

## Consequences
- **One write path:** every write passes the risk check and emits its event in one transaction,
  and the simulator tests exactly that path.
- **Same-origin cookies:** session cookies work with `SameSite=Lax`, no CORS preflights.
- **An extra hop:** browser → Next.js → FastAPI adds a little latency to each API call. Fine for a
  store; measurable in `http_request_duration_seconds`.
- **Generated client to keep current:** regenerate it when the API changes; CI fails if it is
  stale.
- **Discipline needed:** Next.js makes server code easy to add. Code review (and later a lint
  rule banning database and Stripe server SDK imports in `apps/web`) enforces the boundary.
