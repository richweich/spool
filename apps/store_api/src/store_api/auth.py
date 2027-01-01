"""Accounts and server-side sessions (ADR-0002): signup, login, logout, current user.

All session time checks use the database clock (now() in SQL), so every API replica agrees on
when a session expired, whatever its own clock says. Login events are data, so their time comes
from the injected Clock instead (ADR-0006).

Every signup and login attempt is recorded in login_events, with the device and IP it came from.
"""

import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Depends, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common.schemas import (
    CartMerged,
    CartMergedEvent,
    LoginAttempt,
    SignupAttempt,
    StoreEvent,
    UserLoggedIn,
    UserSignedUp,
)
from store_api import outbox
from store_api.carts import CART_COOKIE, KEPT, GuestCartMoved, merge_guest_cart
from store_api.clock import Clock, get_clock
from store_api.db import get_db
from store_api.devices import touch_device
from store_api.errors import ApiError, ErrorResponse
from store_api.hashing import keyed_hash, sha256_hex
from store_api.models import LoginEvent, Session, User
from store_api.net import client_ip, stored_client_ip
from store_api.outbox import new_event_id
from store_api.passwords import hash_password, needs_rehash, verify_password
from store_api.ratelimit import Limit, RateLimiter
from store_api.settings import Settings

SESSION_COOKIE = "spool_session"
# Refresh last_seen_at at most this often: idle timeouts need it, but writing on every request
# would turn every read into a write.
_LAST_SEEN_RESOLUTION = timedelta(minutes=5)

router = APIRouter(prefix="/api/auth", tags=["auth"])
Db = Annotated[AsyncSession, Depends(get_db)]
ClockDep = Annotated[Clock, Depends(get_clock)]
SessionToken = Annotated[str | None, Cookie(alias=SESSION_COOKIE)]
CartToken = Annotated[str | None, Cookie(alias=CART_COOKIE)]


class SignupRequest(BaseModel):
    email: EmailStr
    # Length is the rule that matters (NIST 800-63B); the cap bounds hashing work per request.
    password: str = Field(min_length=10, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)  # no minimum here: don't reveal the policy at login


class CsrfToken(BaseModel):
    csrf_token: str | None


class Me(BaseModel):
    id: uuid.UUID
    email: str
    role: str


class SessionInfo(BaseModel):
    user: Me | None


def normalize_email(email: str) -> str:
    # Lower-casing the whole address is a simplification (the local part is technically
    # case-sensitive) that every real store makes; it stops duplicate accounts by case.
    return email.strip().lower()


def token_hash(token: str) -> str:
    return sha256_hex(token)


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@dataclass(frozen=True)
class _AuthLimits:
    login_failures_per_email: Limit
    login_attempts_per_ip: Limit
    signups_per_ip: Limit


def _limits(request: Request) -> _AuthLimits:
    s = _settings(request)
    return _AuthLimits(
        login_failures_per_email=Limit(
            "login_failures_email",
            s.login_failures_per_email,
            s.login_failures_per_email_window_seconds,
        ),
        login_attempts_per_ip=Limit(
            "login_attempts_ip", s.login_attempts_per_ip, s.login_attempts_per_ip_window_seconds
        ),
        signups_per_ip=Limit("signups_ip", s.signups_per_ip, s.signups_per_ip_window_seconds),
    )


def _ratelimiter(request: Request) -> RateLimiter:
    ratelimiter: RateLimiter = request.app.state.ratelimiter
    return ratelimiter


def _client_ip(request: Request) -> str:
    return client_ip(request, _settings(request).trusted_proxy_hops)


def _stored_ip(request: Request) -> str | None:
    return stored_client_ip(request, _settings(request).trusted_proxy_hops)


def _record_attempt(
    db: AsyncSession,
    request: Request,
    clock: Clock,
    *,
    kind: str,
    email: str,
    device_id: str,
    user: User | None,
    failure_reason: str | None = None,
) -> None:
    """Add a login_events row, and its event for Kafka, to the transaction. The caller commits,
    also before raising."""
    settings = _settings(request)
    now = clock.now()
    email_hmac = keyed_hash(settings.identifier_hmac_key.get_secret_value(), email)
    db.add(
        LoginEvent(
            event_time=now,
            kind=kind,
            success=failure_reason is None,
            failure_reason=failure_reason,
            user_id=user.id if user else None,
            email_hmac=email_hmac,
            device_id=device_id,
            ip=_stored_ip(request),
        )
    )
    hashes = outbox.hashes(db)
    attempt = {
        "user_id_hash": hashes.maybe(user.id if user else None),
        "email_hash": email_hmac,
        "success": failure_reason is None,
        "failure_reason": failure_reason,
        "actor": hashes.actor(request, settings),
    }
    event: StoreEvent
    if kind == "signup":
        payload = SignupAttempt.model_validate(attempt)
        event = UserSignedUp(event_id=new_event_id(), event_time=now, payload=payload)
    else:
        event = UserLoggedIn(
            event_id=new_event_id(), event_time=now, payload=LoginAttempt.model_validate(attempt)
        )
    outbox.record(db, event)


def _login_failure(user: User | None, password_ok: bool) -> str | None:
    """Why a login failed, for login_events only; the client always gets the same 401."""
    if user is None:
        return "unknown_email"
    if not password_ok:
        return "wrong_password"
    if user.status != "active":
        return "account_disabled"
    return None


async def _start_session(
    db: AsyncSession, request: Request, response: Response, user: User, device_id: str
) -> None:
    settings = _settings(request)
    lifetime = timedelta(minutes=settings.session_absolute_lifetime_minutes)
    token = secrets.token_urlsafe(32)
    db.add(
        Session(
            token_hash=token_hash(token),
            user_id=user.id,
            expires_at=func.now() + lifetime,
            device_id=device_id,
            ip=_stored_ip(request),
            csrf_token=secrets.token_urlsafe(32),
        )
    )
    await db.commit()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(lifetime.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


async def _take_guest_cart(
    db: AsyncSession,
    request: Request,
    response: Response,
    clock: Clock,
    user: User,
    cart_token: str | None,
) -> None:
    """Move the visitor's cart into the account; committed with the session that follows. The
    cookie goes too: from now on the cart is found through the session. A guest cart kept for a
    later login (the account cart is being paid for) keeps its cookie."""
    now = clock.now()
    moved = await merge_guest_cart(db, cart_token, user.id, now)
    if isinstance(moved, GuestCartMoved):
        settings = _settings(request)
        hashes = outbox.hashes(db)
        payload = CartMerged(
            from_cart_id=moved.from_cart_id,
            into_cart_id=moved.into_cart_id,
            user_id_hash=hashes.of(user.id),
            item_count=moved.item_count,
            actor=hashes.actor(request, settings),
        )
        outbox.record(db, CartMergedEvent(event_id=new_event_id(), event_time=now, payload=payload))
    if cart_token is not None and moved != KEPT:
        response.delete_cookie(
            CART_COOKIE,
            httponly=True,
            secure=_settings(request).cookie_secure,
            samesite="lax",
            path="/",
        )


async def _end_session(db: AsyncSession, token: str | None) -> None:
    if token:
        await db.execute(delete(Session).where(Session.token_hash == token_hash(token)))
        await db.commit()


async def _session_user(request: Request, db: AsyncSession, token: str | None) -> User | None:
    """The user behind a live session token, or None. Refreshes the session's last_seen_at."""
    if not token:
        return None
    settings = _settings(request)
    idle = timedelta(minutes=settings.session_idle_timeout_minutes)
    session_hash = token_hash(token)
    user = await db.scalar(
        select(User)
        .join(Session, Session.user_id == User.id)
        .where(
            Session.token_hash == session_hash,
            Session.expires_at > func.now(),
            Session.last_seen_at > func.now() - idle,
            User.status == "active",
        )
    )
    if user is None:
        return None
    await db.execute(
        update(Session)
        .where(
            Session.token_hash == session_hash,
            Session.last_seen_at < func.now() - _LAST_SEEN_RESOLUTION,
        )
        .values(last_seen_at=func.now())
    )
    await db.commit()
    return user


async def current_user(request: Request, db: Db, token: SessionToken = None) -> User:
    """The logged-in user, or 401. Use as a dependency on every endpoint that needs a login."""
    user = await _session_user(request, db, token)
    if user is None:
        raise ApiError(401, "not_authenticated", "Log in to continue.")
    return user


async def optional_user(request: Request, db: Db, token: SessionToken = None) -> User | None:
    """The logged-in user, or None for a visitor. For endpoints that also serve guests."""
    return await _session_user(request, db, token)


async def admin_user(user: Annotated[User, Depends(current_user)]) -> User:
    """The logged-in admin: 401 for a visitor, 403 for a customer. The role is read from the
    database on every request, so taking it away works at once."""
    if user.role != "admin":
        raise ApiError(403, "admin_only", "You don't have access to this.")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
AdminUser = Annotated[User, Depends(admin_user)]
OptionalUser = Annotated[User | None, Depends(optional_user)]
_UNAUTHORIZED: dict[int | str, dict[str, Any]] = {401: {"model": ErrorResponse}}


def _me(user: User) -> Me:
    return Me(id=user.id, email=user.email, role=user.role)


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
)
async def signup(
    body: SignupRequest,
    request: Request,
    response: Response,
    db: Db,
    clock: ClockDep,
    cart_token: CartToken = None,
) -> Me:
    limits = _limits(request)
    await _ratelimiter(request).hit(limits.signups_per_ip, _client_ip(request))
    email = normalize_email(body.email)
    user = User(email=email, password_hash=await hash_password(body.password))
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        device_id = await touch_device(db, request, clock)
        _record_attempt(
            db,
            request,
            clock,
            kind="signup",
            email=email,
            device_id=device_id,
            user=None,
            failure_reason="email_taken",
        )
        await db.commit()
        # Telling a signup that the email exists does reveal it; the per-IP signup limit keeps
        # this from becoming a fast enumeration oracle.
        raise ApiError(409, "email_taken", "An account with this email already exists.") from None
    device_id = await touch_device(db, request, clock)
    _record_attempt(db, request, clock, kind="signup", email=email, device_id=device_id, user=user)
    await _take_guest_cart(db, request, response, clock, user, cart_token)
    await _start_session(db, request, response, user, device_id)
    return _me(user)


@router.post("/login", responses={**_UNAUTHORIZED, 429: {"model": ErrorResponse}})
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Db,
    clock: ClockDep,
    token: SessionToken = None,
    cart_token: CartToken = None,
) -> Me:
    email = normalize_email(body.email)
    limits, ratelimiter = _limits(request), _ratelimiter(request)
    # Both checks run before argon2, so a blocked attacker costs a Redis round trip, not CPU.
    await ratelimiter.hit(limits.login_attempts_per_ip, _client_ip(request))
    # Failures are counted per email whether or not the account exists, so a 429 reveals
    # nothing about which emails are registered.
    await ratelimiter.check(limits.login_failures_per_email, email)

    user = await db.scalar(select(User).where(User.email == email))
    password_ok = await verify_password(user.password_hash if user else None, body.password)
    device_id = await touch_device(db, request, clock)
    failure_reason = _login_failure(user, password_ok)
    _record_attempt(
        db,
        request,
        clock,
        kind="login",
        email=email,
        device_id=device_id,
        user=user,
        failure_reason=failure_reason,
    )
    if user is None or failure_reason is not None:
        await db.commit()  # the attempt is recorded even though the request fails
        await ratelimiter.hit(limits.login_failures_per_email, email)
        # One answer for all three reasons (no enumeration); only login_events tells them apart.
        raise ApiError(401, "invalid_credentials", "Wrong email or password.")
    await ratelimiter.reset(limits.login_failures_per_email, email)
    if needs_rehash(user.password_hash):
        user.password_hash = await hash_password(body.password)
    # A fresh session ID on every login: a token planted before login (fixation) stays useless.
    await _end_session(db, token)
    await _take_guest_cart(db, request, response, clock, user, cart_token)
    await _start_session(db, request, response, user, device_id)
    return _me(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, db: Db, token: SessionToken = None) -> None:
    await _end_session(db, token)
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        secure=_settings(request).cookie_secure,
        samesite="lax",
        path="/",
    )


@router.get("/me", responses=_UNAUTHORIZED)
async def me(user: CurrentUser) -> Me:
    return _me(user)


@router.get("/session")
async def session_info(request: Request, db: Db, token: SessionToken = None) -> SessionInfo:
    """Who is signed in, if anyone. Always 200: the web app asks on every page load, and an
    anonymous visitor isn't an auth failure. /me's 401s would count every page view as one in
    http_requests_total and drown the signal an alert on auth failures needs."""
    user = await _session_user(request, db, token)
    return SessionInfo(user=_me(user) if user else None)


@router.get("/csrf")
async def csrf(request: Request, db: Db, token: SessionToken = None) -> CsrfToken:
    """The CSRF token for this session; send it as X-CSRF-Token on unsafe requests (ADR-0004).

    Null, with a 200, when there is no session: visitors make unsafe requests too (the cart),
    need no token for them, and a 401 here would count every visitor's first add to cart as an
    auth failure, as /session explains."""
    if await _session_user(request, db, token) is None:
        return CsrfToken(csrf_token=None)
    value = await db.scalar(
        select(Session.csrf_token).where(Session.token_hash == token_hash(token or ""))
    )
    return CsrfToken(csrf_token=value)
