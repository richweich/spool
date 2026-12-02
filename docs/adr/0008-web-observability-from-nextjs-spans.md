# ADR-0008: Web request logs and metrics come from Next.js's OpenTelemetry spans

- **Status:** Accepted
- **Date:** 2026-12-01
- **Phase:** S1 - Skeleton

## Context
Every service needs structured JSON logs and Prometheus metrics. store-api gets them from a
FastAPI middleware that sees each request's method, route template, status and duration. Next.js 16
has no equivalent hook (checked in the docs for the pinned version):
- `proxy.ts` runs before rendering, and only for matched paths, so it can't see the final status.
- `onRequestError` fires only on errors.

What Next.js does do is trace every request with OpenTelemetry. A spike against the standalone
`server.js` showed what that gives us. With an AsyncLocalStorage context manager registered, each
request has one root span (`next.span_type: BaseServer.handleRequest`). It ends carrying the final
`http.status_code`, the duration, and `http.route`, the matched route template (absent for
unmatched paths and for paths forwarded to store-api). Without the context manager, Next emits
two unlinked spans per request, one with the route and the other with the status.

`prom-client` and `@opentelemetry/sdk-trace-node`/`-base` turned out to be deprecated. Their
successors are `@prometheus-io/client` and `@opentelemetry/sdk-trace` (v3, which needs
`@opentelemetry/api` 1.10.x).

## Decision
- `src/instrumentation.ts` (Node.js runtime only) registers the context manager and a tracer
  provider. That provider has one span processor, `RequestObserver`, and no exporter.
- When a request's root span ends, the observer writes one JSON log line in store-api's shape:
  `event`, `method`, `route`, `status`, `duration_ms`, `trace_id`, `level`, `logger`,
  `timestamp`. It also updates `http_requests_total{method,route,status}` and
  `http_request_duration_seconds{method,route}`, the same names and labels as store-api.
  `/healthz` is counted but not logged.
- The route label is the template, `/api/[proxy]` for anything forwarded to store-api, or
  `unmatched`. It is never the raw path.
- Metrics are served on a **separate port** (`WEB_METRICS_PORT`, default 9464; Compose publishes
  it on 127.0.0.1 only). The app's port faces the internet, so a `/metrics` route handler there
  would publish internal numbers. store-api keeps `/metrics` outside `/api` for the same reason.
- `onRequestError` logs server errors as JSON (`event: request_error`).

## Alternatives considered
- **A custom `server.js` wrapping Next's request handler:** full control, but it replaces the
  standalone server Next generates. Next upgrades can break it, and the self-hosting docs steer
  away from it.
- **Process metrics and error logs only:** tiny, but there are no request counts, latency or
  routes, so Grafana couldn't show web traffic.
- **A full OTel SDK with an OTLP exporter and a collector:** the right shape for Phase 7 tracing,
  but it adds a collector service to the RAM budget now, for metrics we can read in process.

## Consequences
- We depend on two Next.js span attributes, `next.span_type` and `http.route`. They're part of
  Next's documented OpenTelemetry output, but a Next upgrade could rename them. The unit tests pin
  the span shape we rely on, so recheck them on every Next upgrade.
- Logs carry `trace_id`, not store-api's `request_id`. Correlating a web request with its
  store-api request comes with Phase 7: propagate `traceparent` through `proxy.ts`, and add an
  exporter to the same tracer provider.
- Next's startup banner (five lines) stays plain text. It isn't configurable.
- An OTel span processor runs on every request. Its work is small: a map lookup, two metric
  updates and one log line.
