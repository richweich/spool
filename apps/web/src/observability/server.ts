import { createServer } from "node:http";

import { context, trace } from "@opentelemetry/api";
import { AsyncLocalStorageContextManager } from "@opentelemetry/context-async-hooks";
import { TracerProvider } from "@opentelemetry/sdk-trace";
import { Registry, collectDefaultMetrics } from "@prometheus-io/client";

import { log } from "./log";
import { RequestObserver } from "./requests";

const STARTED = Symbol.for("spool.web.observability");

/**
 * Request logs and Prometheus metrics for the Next.js server (Node.js runtime only).
 *
 * /metrics is served on its own port (WEB_METRICS_PORT, default 9464), not by the app: the app's
 * port faces the internet, and metrics are for Prometheus inside the cluster, like store-api's.
 */
export function startObservability(): void {
  const globals = globalThis as Record<symbol, boolean>;
  if (globals[STARTED]) return; // dev server re-runs register() on reload
  globals[STARTED] = true;

  const registry = new Registry();
  collectDefaultMetrics({ register: registry });

  // The context manager puts Next's spans for one request in one trace, so the root span is the
  // one without a parent and carries the matched route.
  context.setGlobalContextManager(new AsyncLocalStorageContextManager().enable());
  trace.setGlobalTracerProvider(
    new TracerProvider({ spanProcessors: [new RequestObserver(registry)] }),
  );

  const port = Number(process.env.WEB_METRICS_PORT ?? 9464);
  createServer(async (request, response) => {
    if (request.method === "GET" && request.url === "/metrics") {
      response.writeHead(200, { "Content-Type": registry.contentType });
      response.end(await registry.metrics());
      return;
    }
    response.writeHead(404).end();
  })
    .on("error", (error) => log("error", "metrics_server_failed", { port, error: String(error) }))
    .listen(port, "0.0.0.0");
}
