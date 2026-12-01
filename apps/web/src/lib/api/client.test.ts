import { beforeEach, describe, expect, it, vi } from "vitest";

const TOKEN = "token-for-this-session";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** A fake store-api: records every request; GET /api/auth/csrf answers like the real one. */
function fakeStoreApi({ loggedIn }: { loggedIn: boolean }) {
  const requests: Request[] = [];
  const fetch = vi.fn(async (request: Request) => {
    requests.push(request);
    const path = new URL(request.url).pathname;
    if (path === "/api/auth/csrf") {
      return loggedIn
        ? json({ csrf_token: TOKEN })
        : json({ error: { code: "not_authenticated", message: "Log in to continue." } }, 401);
    }
    if (path === "/api/auth/logout") return new Response(null, { status: 204 });
    return json({});
  });
  const to = (path: string) => requests.filter((r) => new URL(r.url).pathname === path);
  return { fetch, requests, to };
}

/**
 * A fresh copy of the client module wired to `fetch`. Two reasons it can't be a top-level import:
 * openapi-fetch captures globalThis.fetch when the client is created, and the CSRF token cache
 * is module state that would leak from one test into the next.
 */
async function loadClient(fetch: (request: Request) => Promise<Response>) {
  vi.resetModules();
  vi.stubGlobal("fetch", fetch);
  return (await import("./client")).api;
}

const credentials = { email: "alex@example.com", password: "correct horse battery" };

describe("CSRF token on unsafe requests (ADR-0004)", () => {
  let server: ReturnType<typeof fakeStoreApi>;
  beforeEach(() => {
    server = fakeStoreApi({ loggedIn: true });
  });

  it("sends the session's token on logout", async () => {
    // The PR 2 bug: logout went out without a token and the server answered 403.
    const api = await loadClient(server.fetch);
    await api.POST("/api/auth/logout");
    const [logout] = server.to("/api/auth/logout");
    expect(logout?.headers.get("X-CSRF-Token")).toBe(TOKEN);
  });

  it("never fetches or sends a token for signup and login", async () => {
    const api = await loadClient(server.fetch);
    await api.POST("/api/auth/signup", { body: credentials });
    await api.POST("/api/auth/login", { body: credentials });
    expect(server.to("/api/auth/csrf")).toHaveLength(0);
    for (const request of server.requests) expect(request.headers.has("X-CSRF-Token")).toBe(false);
  });

  it("leaves safe requests alone", async () => {
    const api = await loadClient(server.fetch);
    await api.GET("/api/auth/me");
    expect(server.requests).toHaveLength(1);
    expect(server.requests[0]?.headers.has("X-CSRF-Token")).toBe(false);
  });

  it("fetches the token once for concurrent requests", async () => {
    const api = await loadClient(server.fetch);
    await Promise.all([api.POST("/api/auth/logout"), api.POST("/api/auth/logout")]);
    expect(server.to("/api/auth/csrf")).toHaveLength(1);
    for (const logout of server.to("/api/auth/logout")) {
      expect(logout.headers.get("X-CSRF-Token")).toBe(TOKEN);
    }
  });

  it("forgets the token when the session changes", async () => {
    const api = await loadClient(server.fetch);
    await api.POST("/api/auth/logout");
    await api.POST("/api/auth/login", { body: credentials });
    await api.POST("/api/auth/logout");
    expect(server.to("/api/auth/csrf")).toHaveLength(2); // a new session needs its own token
  });

  it("sends no token when logged out, and still sends the request", async () => {
    const loggedOut = fakeStoreApi({ loggedIn: false });
    const api = await loadClient(loggedOut.fetch);
    await api.POST("/api/auth/logout");
    const [logout] = loggedOut.to("/api/auth/logout");
    expect(logout).toBeDefined();
    expect(logout?.headers.has("X-CSRF-Token")).toBe(false);
  });
});
