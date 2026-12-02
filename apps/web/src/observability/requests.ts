import type { ReadableSpan, SpanProcessor } from "@opentelemetry/sdk-trace";
import { Counter, Histogram, type Registry } from "@prometheus-io/client";

import { log } from "./log";

// Next.js has no hook that runs after a request with its final status, but it traces every
// request: the root span (next.span_type BaseServer.handleRequest) ends with http.status_code,
// the duration, and http.route, the route template ("/login", "/products/[slug]"), once Next
// has matched one. ADR-0008.
const REQUEST_SPAN = "BaseServer.handleRequest";
// Probes and scrapes run every few seconds; logging them would drown out real traffic.
const QUIET_PATHS = new Set(["/healthz"]);

/** The route label: a template, never the raw path (one time series per URL would grow without
 * bound). Same labels as store-api, so one dashboard fits both. */
export function routeLabel(attributes: ReadableSpan["attributes"]): string {
  const route = attributes["http.route"];
  if (typeof route === "string" && route) return route;
  const target = String(attributes["http.target"] ?? "");
  // Forwarded to store-api by src/proxy.ts; store-api labels its own route.
  if (target === "/api" || target.startsWith("/api/")) return "/api/[proxy]";
  return "unmatched";
}

export class RequestObserver implements SpanProcessor {
  private readonly requests: Counter<"method" | "route" | "status">;
  private readonly latency: Histogram<"method" | "route">;

  constructor(registry: Registry) {
    this.requests = new Counter({
      name: "http_requests_total",
      help: "HTTP requests handled.",
      labelNames: ["method", "route", "status"],
      registers: [registry],
    });
    this.latency = new Histogram({
      name: "http_request_duration_seconds",
      help: "HTTP request latency in seconds.",
      labelNames: ["method", "route"],
      registers: [registry],
    });
  }

  onStart(): void {}

  onEnd(span: ReadableSpan): void {
    if (span.attributes["next.span_type"] !== REQUEST_SPAN || span.parentSpanContext) return;
    const method = String(span.attributes["http.method"] ?? "UNKNOWN");
    const status = String(span.attributes["http.status_code"] ?? 500);
    const route = routeLabel(span.attributes);
    const seconds = span.duration[0] + span.duration[1] / 1e9;

    this.requests.labels(method, route, status).inc();
    this.latency.labels(method, route).observe(seconds);
    const target = String(span.attributes["http.target"] ?? "");
    if (!QUIET_PATHS.has(target.split("?")[0] ?? "")) {
      log("info", "request", {
        method,
        route,
        status: Number(status),
        duration_ms: Math.round(seconds * 10_000) / 10,
        trace_id: span.spanContext().traceId,
      });
    }
  }

  async forceFlush(): Promise<void> {}

  async shutdown(): Promise<void> {}
}
