"""SQLAlchemy models for the store database. Migrations in store_api/migrations must match them
(an integration test compares the two)."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    # Every datetime column is TIMESTAMPTZ: instants, never local wall-clock times.
    type_annotation_map = {datetime: DateTime(timezone=True)}


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('customer', 'admin')", name="users_role_valid"),
        CheckConstraint("status IN ('active', 'disabled')", name="users_status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # Stored lower-cased (see auth.normalize_email), so the unique index is case-insensitive.
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str]
    role: Mapped[str] = mapped_column(server_default="customer")
    status: Mapped[str] = mapped_column(server_default="active")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Session(Base):
    """A logged-in browser (ADR-0002). The cookie holds a random token; only its SHA-256 lives
    here, so a database leak yields no usable sessions. Deleting the row logs the user out."""

    __tablename__ = "sessions"
    __table_args__ = (Index("sessions_user_id_idx", "user_id"),)

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"))
    ip: Mapped[str | None] = mapped_column(INET)  # None when the address wasn't a valid IP
    # Synchronizer token (ADR-0004). Stored as-is: useless without the session cookie itself.
    csrf_token: Mapped[str] = mapped_column(String(43))


class Device(Base):
    """A browser, recognized by its device-ID cookie (see devices.py). `id` is the cookie's
    SHA-256. Written only on meaningful actions (signup, login, orders), not on every visit."""

    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_seen: Mapped[datetime]
    last_seen: Mapped[datetime]
    user_agent: Mapped[str | None] = mapped_column(String(512))


LOGIN_FAILURE_REASONS = ("unknown_email", "wrong_password", "account_disabled", "email_taken")


class LoginEvent(Base):
    """One row per signup or login attempt, successful or not: account-takeover and
    credential-stuffing signals. Append-only. Requests refused by a rate limit aren't recorded:
    the limit exists to make blocked attempts cheap, and a write per attempt would undo that.

    failure_reason is internal and finer than the API's answer, which is always the same 401
    (no enumeration). email_hmac is a keyed hash of the normalized email, so "one device tries
    many accounts" is countable even for emails with no account, without storing the email."""

    __tablename__ = "login_events"
    __table_args__ = (
        CheckConstraint("kind IN ('signup', 'login')", name="login_events_kind_valid"),
        CheckConstraint(
            "failure_reason IN ("
            + ", ".join(f"'{reason}'" for reason in LOGIN_FAILURE_REASONS)
            + ")",
            name="login_events_failure_reason_valid",
        ),
        CheckConstraint(
            "success = (failure_reason IS NULL)", name="login_events_success_has_no_reason"
        ),
        Index("login_events_user_id_event_time_idx", "user_id", "event_time"),
        Index("login_events_device_id_event_time_idx", "device_id", "event_time"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # From the Clock (ADR-0006), not the database: sim time when the simulator drives the store.
    event_time: Mapped[datetime]
    kind: Mapped[str]
    success: Mapped[bool]
    failure_reason: Mapped[str | None]
    # The account involved, when one exists. SET NULL keeps the security history if an account
    # is deleted; email_hmac still ties its rows together.
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    email_hmac: Mapped[str] = mapped_column(String(64))
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"))
    ip: Mapped[str | None] = mapped_column(INET)
