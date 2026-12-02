import type { Instrumentation } from "next";

// Runs once when a Next.js server starts, before it takes requests.
export async function register(): Promise<void> {
  // Edge runtime has no node:http or AsyncLocalStorage-based tracing; we don't use it anyway.
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  const { startObservability } = await import("./observability/server");
  startObservability();
}

// Server-side render and route errors, as one JSON line each (Next also prints its own trace).
export const onRequestError: Instrumentation.onRequestError = async (error, request, context) => {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  const { log } = await import("./observability/log");
  const { message, digest } = error as Error & { digest?: string };
  log("error", "request_error", {
    method: request.method,
    route: context.routePath,
    route_type: context.routeType,
    message,
    digest,
  });
};
