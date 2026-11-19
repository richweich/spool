# ADR-0002: Server-side sessions, not JWTs

- **Status:** Accepted
- **Date:** 2026-11-19
- **Phase:** S1 - Skeleton

## Context
After login, the browser must prove who it is on every request to `store-api`. Two common ways:

- **Server-side session:** the cookie holds a random, meaningless ID. The server looks it up in a
  store to find the user. State lives on the server.
- **JWT:** the cookie (or an `Authorization` header) holds a signed token that carries the claims
  itself (`sub`, `exp`, ...). The server checks the signature; no lookup. State lives in the token.

What matters for Spool:

- **One backend.** Only `store-api` issues and checks logins. Next.js is frontend-only and reaches
  the API same-origin through the `/api/*` rewrite, so a plain cookie works.
- **This is a fraud project.** Account takeover is one of the attack patterns the simulator
  produces. When the risk system or an analyst flags a hijacked account, the attacker's login
  must stop working on the next request, not when a token expires.
- **Login context is a fraud signal.** Device, IP and number of active sessions per user feed
  features (`docs/STOREFRONT.md` → data model).
- Traffic is small: one API, tens of requests per second from the simulator.

## Decision
Server-side sessions in Postgres (`sessions` table in the `store` database).

- On login, generate 32 random bytes (`secrets.token_urlsafe`), send them in the cookie, and
  store only their SHA-256 hash with `user_id`, `device_id`, `ip`, `created_at`, `last_seen_at`
  and `expires_at`. A leaked database dump then contains no usable session IDs.
- Cookie: `HttpOnly` (JavaScript can't read it), `Secure` outside local dev, `SameSite=Lax`,
  `Path=/`.
- Expiry: idle timeout plus an absolute lifetime, both checked server-side.
- Always a new session ID on login (stops session fixation). Password change or an
  account-takeover flag deletes every session of that user.
- Logout deletes the row. "Log out everywhere" deletes all rows for the user.

## Alternatives considered

**JWT in a cookie (stateless).**
- Pros: no lookup per request; any service holding the public key can verify it.
- Cons: cannot be revoked before `exp`. The fixes add back what JWTs were supposed to remove:
  - short expiry plus refresh tokens: the refresh tokens need server-side storage and rotation,
    and a stolen access token still works until it expires;
  - a denylist checked on every request: a per-request lookup, i.e. sessions with extra steps.
- Also: tokens get large, claims go stale (role changes don't apply until the token is
  refreshed), and the signing key is a single high-value secret to rotate. Easy to get wrong
  (`alg` confusion, missing `exp`/`aud` checks).

**JWT in `localStorage`, sent as a bearer header.**
- Not sent automatically, so there is no CSRF risk, but any XSS can read the token and send it
  elsewhere. An `HttpOnly` cookie can't be read by script. Rejected.

**Sessions in Redis instead of Postgres.**
- Faster lookup and native TTLs, but sessions would be lost if Redis restarts without
  persistence. The `store` profile would also need Redis from day one, and we couldn't join
  sessions to users and devices for fraud features. One indexed primary-key lookup in Postgres
  costs well under a millisecond at our scale. Revisit if session lookups ever show up in
  latency metrics. Redis stays for rate limits.

## Consequences
- **One database read per authenticated request.** Negligible here, and visible in the
  `http_request_duration_seconds` histogram if that changes.
- **Cookies are sent automatically, so CSRF protection is required**: `SameSite=Lax` plus a CSRF
  token on every state-changing request (separate S1 task).
- **Instant revocation** is available to the risk system and analysts: a session delete takes
  effect on the next request.
- Expired rows pile up: the worker deletes them periodically.
- If other services ever need to know the user (e.g. a separate admin API), they call
  `store-api` or we revisit this ADR. JWTs are the usual answer when many services must verify
  identity without a shared store, e.g. OAuth access tokens across microservices.
