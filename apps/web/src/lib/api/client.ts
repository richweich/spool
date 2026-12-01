import createClient, { type Middleware } from "openapi-fetch";

import type { paths } from "./schema";

// Typed client for store-api. Paths, parameters, request bodies and responses all come from
// schema.d.ts, which is generated from store-api's OpenAPI schema (`make api-client`).
// baseUrl "" means same-origin: the browser calls /api/* here and src/proxy.ts forwards it.
// fetch is looked up per call, not captured at import (openapi-fetch's default), so tests can
// stub globalThis.fetch without re-importing every module that uses the client.
export const api = createClient<paths>({
  baseUrl: "",
  fetch: (request) => globalThis.fetch(request),
});

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
// Work without a session, so the server doesn't check a token on them (mirrors store-api's csrf.py).
const TOKEN_EXEMPT_PATHS = new Set(["/api/auth/signup", "/api/auth/login"]);
// Start or end a session: the cached token is stale after them.
const SESSION_CHANGING_PATHS = new Set([...TOKEN_EXEMPT_PATHS, "/api/auth/logout"]);

// CSRF (ADR-0004): every unsafe request carries the session's token in X-CSRF-Token. The token
// is fetched once per session and cached in memory, never in localStorage.
let csrfToken: Promise<string | null> | null = null;

async function fetchCsrfToken(): Promise<string | null> {
  const { data } = await api.GET("/api/auth/csrf");
  return data?.csrf_token ?? null; // null when logged out: then no token is needed
}

const csrf: Middleware = {
  async onRequest({ request, schemaPath }) {
    if (!UNSAFE_METHODS.has(request.method) || TOKEN_EXEMPT_PATHS.has(schemaPath)) return;
    csrfToken ??= fetchCsrfToken();
    const token = await csrfToken;
    if (token) request.headers.set("X-CSRF-Token", token);
    return request;
  },
  onResponse({ response, schemaPath }) {
    // Forget the token when the session changes, or when the server says it no longer matches.
    if (SESSION_CHANGING_PATHS.has(schemaPath) || response.status === 403) csrfToken = null;
  },
};

api.use(csrf);
