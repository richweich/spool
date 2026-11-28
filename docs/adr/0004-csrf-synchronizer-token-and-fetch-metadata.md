# ADR-0004: CSRF protection: synchronizer token plus Fetch-Metadata check

- **Status:** Accepted
- **Date:** 2026-11-28
- **Phase:** S1 - Skeleton

## Context
ADR-0002 put the session in a cookie. Browsers attach cookies automatically, so any site the user
visits can make their browser send a state-changing request to Spool as them (CSRF). The session
cookie is `SameSite=Lax`, which stops most cross-site POSTs, but not all: same-site subdomains,
older browsers, and any state change behind a GET still get through.

Spool's state-changing requests include logout, password change and, later, checkout and gift
card redemption. Signup and login happen before a session exists. The simulator calls the API
without a browser.

## Decision
Two layers, both enforced by one app-wide dependency (secure by default: a new endpoint is covered
without opting in).

1. **Synchronizer token.** Each session gets a random CSRF token, stored in its `sessions` row and
   rotated with the session. The page reads it from `GET /api/auth/csrf` and sends it in the
   `X-CSRF-Token` header. Every unsafe request (POST, PUT, PATCH, DELETE) that carries a session
   cookie must send the matching token (constant-time comparison), or gets 403 `csrf_failed`.
   Signup and login are exempt from this layer (not from layer 2): they must work without a
   session, and switching accounts shouldn't need the old session's token.
2. **Fetch-Metadata check.** Every unsafe request whose `Sec-Fetch-Site` header is `cross-site` or
   `same-site` gets 403. Browsers set this header and pages can't forge it. Requests without it
   (simulator, curl, server-to-server) pass: only a browser can be tricked into CSRF. This layer
   covers signup and login, where no session (and so no token) exists yet: it stops *login CSRF*,
   where an attacker logs the victim into the attacker's account.

The token is stored as-is, not hashed. Unlike the session token it grants nothing on its own: it
is only useful together with the victim's session cookie, which stays hashed.

## Alternatives considered
- **Synchronizer token only.** Leaves signup and login unprotected (login CSRF) unless we add
  anonymous pre-sessions: more state and more code for the same result as layer 2.
- **Signed double-submit cookie.** Stateless, works before login, but adds a signing secret to
  manage and rotate. With server-side sessions we already have the state it avoids.
- **Fetch-Metadata only.** Simplest (Go's standard library does this since 1.25). Rejected as the
  only layer because it depends entirely on browser headers; the token keeps protection explicit
  and testable, and is what interviewers usually expect to hear about.

## Consequences
- The web client must fetch the token after login and attach it to unsafe requests
  (`apps/web/src/lib/api/client.ts` does this in one place).
- One extra primary-key read per unsafe request; reads are unaffected.
- Existing sessions are dropped by the migration that adds the token: everyone logs in again once.
- Exit question for S1 answered here: SameSite=Lax is not enough on its own, and the token is the
  part that survives same-site and old-browser cases.
