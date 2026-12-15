import { vi } from "vitest";

type Handler = (request: Request) => Response | Promise<Response>;

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

export function apiError(status: number, code: string, message: string): Response {
  return json({ error: { code, message } }, status);
}

/**
 * A fake store-api behind globalThis.fetch. Routes are "METHOD /path"; anything else is a 404.
 * Every request is recorded, so tests can assert on what the browser would have sent.
 */
export function fakeStoreApi(routes: Record<string, Handler>) {
  const requests: Request[] = [];
  const fetch = vi.fn(async (request: Request) => {
    requests.push(request);
    const handler = routes[`${request.method} ${new URL(request.url).pathname}`];
    return handler ? handler(request) : apiError(404, "not_found", "Not found.");
  });
  vi.stubGlobal("fetch", fetch);
  const to = (path: string) => requests.filter((r) => new URL(r.url).pathname === path);
  // `routes` is live: a test can add or change a handler after setup.
  return { fetch, requests, to, routes };
}
