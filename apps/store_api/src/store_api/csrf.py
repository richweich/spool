"""CSRF protection (ADR-0004), applied to every route as an app-wide dependency.

1. Fetch-Metadata: browsers label each request with Sec-Fetch-Site, and pages can't forge it.
   Unsafe requests labelled cross-site or same-site are refused. Requests without the header
   (simulator, curl) pass: only a browser can be tricked into CSRF.
2. Synchronizer token: an unsafe request that carries a session cookie must also carry that
   session's token in X-CSRF-Token. Another site can make the browser send the cookie, but it
   can't read our pages, so it can't know the token.
"""

import secrets

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from store_api.auth import SESSION_COOKIE, token_hash
from store_api.errors import ApiError
from store_api.models import Session

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_HEADER = "x-csrf-token"
_REJECTED_SITES = frozenset({"cross-site", "same-site"})
# Signup and login work without a session, so the token can't apply to them; a forged one is
# login CSRF, which the Fetch-Metadata layer stops. Logging in from an old session (switching
# accounts) shouldn't need that old session's token either.
_TOKEN_EXEMPT_PATHS = frozenset({"/api/auth/signup", "/api/auth/login"})


async def csrf_protect(request: Request) -> None:
    if request.method not in UNSAFE_METHODS:
        return
    if request.headers.get("sec-fetch-site") in _REJECTED_SITES:
        raise ApiError(403, "csrf_failed", "Cross-site request refused.")

    session_token = request.cookies.get(SESSION_COOKIE)
    if not session_token or request.url.path in _TOKEN_EXEMPT_PATHS:
        return  # no ambient credentials, nothing to forge
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as db:
        expected = await db.scalar(
            select(Session.csrf_token).where(Session.token_hash == token_hash(session_token))
        )
    if expected is None:
        return  # unknown or deleted session: it carries no authority; the endpoint answers 401
    sent = request.headers.get(CSRF_HEADER, "")
    # compare_digest takes the same time wherever the strings differ, so response timing
    # doesn't leak how much of a guessed token was right.
    if not secrets.compare_digest(sent.encode(), expected.encode()):
        raise ApiError(403, "csrf_failed", "Missing or wrong CSRF token. Reload the page.")
