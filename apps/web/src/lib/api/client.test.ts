import { beforeEach, describe, expect, it, vi } from "vitest";


import { apiError, fakeStoreApi, json } from "@/test/fake-store-api";

const TOKEN = "token-for-this-session";
const LAMP = "0b6a7c1e-1d2f-4a3b-9c4d-5e6f7a8b9c0d";

/** store-api as the CSRF middleware sees it: GET /api/auth/csrf answers like the real one. */
function storeApi({ loggedIn }: { loggedIn: boolean }) {
  return fakeStoreApi({
    "GET /api/auth/csrf": () =>
      json({ csrf_token: loggedIn ? TOKEN : null }),
    "POST /api/auth/logout": () => new Response(null, { status: 204 }),
    "POST /api/auth/signup": () => json({}, 201),
    "POST /api/auth/login": () => json({}),
    "GET /api/auth/me": () => json({}),
  });
}

/** A fresh copy of the client module: its CSRF token cache would otherwise leak between tests. */
async function loadClient() {
  vi.resetModules();
  return (await import("./client")).api;
}

const credentials = { email: "alex@example.com", password: "correct horse battery" };

describe("CSRF token on unsafe requests (ADR-0004)", () => {
  let server: ReturnType<typeof storeApi>;
  beforeEach(() => {
    server = storeApi({ loggedIn: true });
  });

  it("sends the session's token on logout", async () => {
    // The PR 2 bug: logout went out without a token and the server answered 403.
    const api = await loadClient();
    await api.POST("/api/auth/logout");
    const [logout] = server.to("/api/auth/logout");
    expect(logout?.headers.get("X-CSRF-Token")).toBe(TOKEN);
  });

  it("never fetches or sends a token for signup and login", async () => {
    const api = await loadClient();
    await api.POST("/api/auth/signup", { body: credentials });
    await api.POST("/api/auth/login", { body: credentials });
    expect(server.to("/api/auth/csrf")).toHaveLength(0);
    for (const request of server.requests) expect(request.headers.has("X-CSRF-Token")).toBe(false);
  });

  it("leaves safe requests alone", async () => {
    const api = await loadClient();
    await api.GET("/api/auth/me");
    expect(server.requests).toHaveLength(1);
    expect(server.requests[0]?.headers.has("X-CSRF-Token")).toBe(false);
  });

  it("fetches the token once for concurrent requests", async () => {
    const api = await loadClient();
    await Promise.all([api.POST("/api/auth/logout"), api.POST("/api/auth/logout")]);
    expect(server.to("/api/auth/csrf")).toHaveLength(1);
    for (const logout of server.to("/api/auth/logout")) {
      expect(logout.headers.get("X-CSRF-Token")).toBe(TOKEN);
    }
  });

  it("forgets the token when the session changes", async () => {
    const api = await loadClient();
    await api.POST("/api/auth/logout");
    await api.POST("/api/auth/login", { body: credentials });
    await api.POST("/api/auth/logout");
    expect(server.to("/api/auth/csrf")).toHaveLength(2); // a new session needs its own token
  });

  it("sends no token when logged out, and still sends the request", async () => {
    const loggedOut = storeApi({ loggedIn: false });
    const api = await loadClient();
    await api.POST("/api/auth/logout");
    const [logout] = loggedOut.to("/api/auth/logout");
    expect(logout).toBeDefined();
    expect(logout?.headers.has("X-CSRF-Token")).toBe(false);
  });

  it("drops the cached token when the server refuses it, and fetches a fresh one", async () => {
    // The session behind the cached token was replaced elsewhere (another tab logged in again).
    let current = "first-token";
    const server = fakeStoreApi({
      "GET /api/auth/csrf": () => json({ csrf_token: current }),
      "POST /api/cart/items": (request) =>
        request.headers.get("X-CSRF-Token") === current
          ? json({ lines: [], item_count: 0, subtotal_cents: 0 })
          : apiError(403, "csrf_failed", "Missing or wrong CSRF token. Reload the page."),
    });
    const api = await loadClient();
    const add = () => api.POST("/api/cart/items", { body: { product_id: LAMP, quantity: 1 } });

    expect((await add()).response.status).toBe(200);
    current = "second-token";
    expect((await add()).response.status).toBe(403); // the stale token, refused
    expect((await add()).response.status).toBe(200); // a fresh token, accepted
    expect(server.to("/api/auth/csrf")).toHaveLength(2);
  });
});
