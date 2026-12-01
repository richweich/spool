"""Device IDs: a long-lived random cookie that recognizes the same browser across sessions.

Unlike the session cookie it survives logout and account switches, which is the point: "one
device, many accounts" and "known account, new device" are fraud signals (STOREFRONT.md §5).

Every API response to a browser without the cookie sets one; that costs nothing. The `devices`
row is written only when something meaningful happens (signup, login, later orders), so crawlers
and one-off visitors don't fill the table. Only the SHA-256 of the cookie is stored, as for
sessions: a device ID isn't a credential today, but "trusted device" logic could make it one.
"""

import re
import secrets
from collections.abc import Awaitable, Callable
from datetime import timedelta

from fastapi import FastAPI, Request, Response
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.clock import Clock
from store_api.hashing import sha256_hex
from store_api.models import Device
from store_api.settings import Settings

DEVICE_COOKIE = "spool_device"
# Browsers cap cookie lifetime at 400 days (RFC 6265bis); the cookie is refreshed on every
# signup and login, so an active browser keeps its ID indefinitely.
_COOKIE_MAX_AGE = timedelta(days=400)
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")  # secrets.token_urlsafe(32)
_USER_AGENT_MAX = 512


def _valid(token: str | None) -> bool:
    return token is not None and _TOKEN_PATTERN.fullmatch(token) is not None


def device_id(request: Request) -> str:
    """The stored ID (hash) of this request's device. S7 adds X-Sim-Device-Id here."""
    token: str = request.state.device_token
    return sha256_hex(token)


async def touch_device(db: AsyncSession, request: Request, clock: Clock) -> str:
    """Record that this device did something meaningful; returns its ID. Doesn't commit."""
    now = clock.now()
    user_agent = (request.headers.get("user-agent") or "")[:_USER_AGENT_MAX] or None
    statement = insert(Device).values(
        id=device_id(request), first_seen=now, last_seen=now, user_agent=user_agent
    )
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[Device.id],
            # The latest user agent: browsers update theirs every few weeks.
            set_={"last_seen": now, "user_agent": statement.excluded.user_agent},
        )
    )
    request.state.device_touched = True  # refresh the cookie's expiry on this response
    return device_id(request)


def install(app: FastAPI, settings: Settings) -> None:
    @app.middleware("http")
    async def device_cookie(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if not request.url.path.startswith("/api/"):
            return await call_next(request)  # probes and /metrics: not visitors
        token = request.cookies.get(DEVICE_COOKIE)
        is_new = not _valid(token)
        # An invalid value (tampered, truncated) gets replaced rather than trusted or stored.
        request.state.device_token = secrets.token_urlsafe(32) if is_new else token
        request.state.device_touched = False
        response = await call_next(request)
        if is_new or request.state.device_touched:
            response.set_cookie(
                DEVICE_COOKIE,
                request.state.device_token,
                max_age=int(_COOKIE_MAX_AGE.total_seconds()),
                httponly=True,
                secure=settings.cookie_secure,
                samesite="lax",
                path="/",
            )
        return response
