// @vitest-environment node
import type { ReadableSpan } from "@opentelemetry/sdk-trace";
import { Registry } from "@prometheus-io/client";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RequestObserver, routeLabel } from "./requests";

const TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736";

/** An ended span shaped like the ones Next.js 16 emits (recorded from the standalone server). */
function span(
  attributes: Record<string, unknown>,
  { parent = false, ms = 12.5 }: { parent?: boolean; ms?: number } = {},
): ReadableSpan {
  return {
    attributes: { "next.span_type": "BaseServer.handleRequest", "http.method": "GET", ...attributes },
    parentSpanContext: parent ? { traceId: TRACE_ID, spanId: "1", traceFlags: 1 } : undefined,
    duration: [Math.floor(ms / 1000), Math.round((ms % 1000) * 1e6)],
    spanContext: () => ({ traceId: TRACE_ID, spanId: "2", traceFlags: 1 }),
  } as unknown as ReadableSpan;
}

describe("routeLabel", () => {
  it("uses the route template Next matched", () => {
    expect(routeLabel({ "http.route": "/products/[slug]", "http.target": "/products/mug" })).toBe(
      "/products/[slug]",
    );
  });

  it("groups everything forwarded to store-api under one label", () => {
    expect(routeLabel({ "http.target": "/api/auth/session" })).toBe("/api/[proxy]");
  });

  it("never uses the raw path for requests that matched nothing", () => {
    expect(routeLabel({ "http.target": "/wp-login.php?x=1" })).toBe("unmatched");
  });
});

describe("RequestObserver", () => {
  let registry: Registry;
  let observer: RequestObserver;
  let lines: Record<string, unknown>[];

  beforeEach(() => {
    registry = new Registry();
    observer = new RequestObserver(registry);
    lines = [];
    vi.spyOn(process.stdout, "write").mockImplementation((chunk) => {
      lines.push(JSON.parse(String(chunk)));
      return true;
    });
  });

  it("logs one JSON line per request in store-api's shape", () => {
    observer.onEnd(
      span({ "http.route": "/login", "http.target": "/login", "http.status_code": 200 }),
    );
    expect(lines).toHaveLength(1);
    expect(lines[0]).toMatchObject({
      event: "request",
      level: "info",
      logger: "web",
      method: "GET",
      route: "/login",
      status: 200,
      duration_ms: 12.5,
      trace_id: TRACE_ID,
    });
    expect(typeof lines[0]?.timestamp).toBe("string");
  });

  it("counts requests by method, route and status, and times them", async () => {
    observer.onEnd(span({ "http.target": "/nope", "http.status_code": 404 }));
    const text = await registry.metrics();
    expect(text).toContain('http_requests_total{method="GET",route="unmatched",status="404"} 1');
    expect(text).toContain('http_request_duration_seconds_count{method="GET",route="unmatched"} 1');
    expect(text).not.toContain("/nope");
  });

  it("ignores child spans and spans that aren't requests", async () => {
    observer.onEnd(span({ "http.route": "/login", "http.status_code": 200 }, { parent: true }));
    observer.onEnd(span({ "next.span_type": "AppRender.getBodyResult" }));
    expect(lines).toHaveLength(0);
    expect(await registry.metrics()).not.toContain("http_requests_total{");
  });

  it("counts probes but doesn't log them", async () => {
    observer.onEnd(span({ "http.route": "/healthz", "http.target": "/healthz", "http.status_code": 200 }));
    expect(lines).toHaveLength(0);
    expect(await registry.metrics()).toContain('route="/healthz",status="200"} 1');
  });
});
