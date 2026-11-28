"""Accounts and server-side sessions (ADR-0002): signup, login, logout, current user.

All session time checks use the database clock (now() in SQL), so every API replica agrees on
when a session expired, whatever its own clock says.
"""

import hashlib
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

from store_api.db import get_db
from store_api.errors import ApiError, ErrorResponse
from store_api.models import Session, User
from store_api.net import client_ip
from store_api.passwords import hash_password, needs_rehash, verify_password
from store_api.ratelimit import Limit, RateLimiter
from store_api.settings import Settings

SESSION_COOKIE = "spool_session"
# Refresh last_seen_at at most this often: idle timeouts need it, but writing on every request
# would turn every read into a write.
_LAST_SEEN_RESOLUTION = timedelta(minutes=5)

router = APIRouter(prefix="/api/auth", tags=["auth"])
Db = Annotated[AsyncSession, Depends(get_db)]
SessionToken = Annotated[str | None, Cookie(alias=SESSION_COOKIE)]


class SignupRequest(BaseModel):
    email: EmailStr
    # Length is the rule that matters (NIST 800-63B); the cap bounds hashing work per request.
    password: str = Field(min_length=10, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)  # no minimum here: don't reveal the policy at login


class CsrfToken(BaseModel):
    csrf_token: str


class Me(BaseModel):
    id: uuid.UUID
    email: str
    role: str


def normalize_email(email: str) -> str:
    # Lower-casing the whole address is a simplification (the local part is technically
    # case-sensitive) that every real store makes; it stops duplicate accounts by case.
    return email.strip().lower()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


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


async def _start_session(
    db: AsyncSession, request: Request, response: Response, user: User
) -> None:
    settings = _settings(request)
    lifetime = timedelta(minutes=settings.session_absolute_lifetime_minutes)
    token = secrets.token_urlsafe(32)
    db.add(
        Session(
            token_hash=token_hash(token),
            user_id=user.id,
            expires_at=func.now() + lifetime,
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


async def _end_session(db: AsyncSession, token: str | None) -> None:
    if token:
        await db.execute(delete(Session).where(Session.token_hash == token_hash(token)))
        await db.commit()


async def current_user(request: Request, db: Db, token: SessionToken = None) -> User:
    """The logged-in user, or 401. Use as a dependency on every endpoint that needs a login."""
    if not token:
        raise ApiError(401, "not_authenticated", "Log in to continue.")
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
        raise ApiError(401, "not_authenticated", "Log in to continue.")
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


CurrentUser = Annotated[User, Depends(current_user)]
_UNAUTHORIZED: dict[int | str, dict[str, Any]] = {401: {"model": ErrorResponse}}


def _me(user: User) -> Me:
    return Me(id=user.id, email=user.email, role=user.role)


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
)
async def signup(body: SignupRequest, request: Request, response: Response, db: Db) -> Me:
    limits = _limits(request)
    await _ratelimiter(request).hit(limits.signups_per_ip, _client_ip(request))
    user = User(email=normalize_email(body.email), password_hash=await hash_password(body.password))
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        # Telling a signup that the email exists does reveal it; the login rate limit (next PR)
        # also covers signup to keep this from becoming an enumeration oracle.
        raise ApiError(409, "email_taken", "An account with this email already exists.") from None
    await _start_session(db, request, response, user)
    return _me(user)


@router.post("/login", responses={**_UNAUTHORIZED, 429: {"model": ErrorResponse}})
async def login(
    body: LoginRequest, request: Request, response: Response, db: Db, token: SessionToken = None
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
    if user is None or not password_ok or user.status != "active":
        await ratelimiter.hit(limits.login_failures_per_email, email)
        # One answer for unknown email, wrong password and disabled account (no enumeration).
        raise ApiError(401, "invalid_credentials", "Wrong email or password.")
    await ratelimiter.reset(limits.login_failures_per_email, email)
    if needs_rehash(user.password_hash):
        user.password_hash = await hash_password(body.password)
    # A fresh session ID on every login: a token planted before login (fixation) stays useless.
    await _end_session(db, token)
    await _start_session(db, request, response, user)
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


@router.get("/csrf", responses=_UNAUTHORIZED)
async def csrf(user: CurrentUser, db: Db, token: SessionToken = None) -> CsrfToken:
    """The CSRF token for this session; send it as X-CSRF-Token on unsafe requests (ADR-0004)."""
    value = await db.scalar(
        select(Session.csrf_token).where(Session.token_hash == token_hash(token or ""))
    )
    if value is None:  # unreachable after current_user, but never hand out an empty token
        raise ApiError(401, "not_authenticated", "Log in to continue.")
    return CsrfToken(csrf_token=value)
