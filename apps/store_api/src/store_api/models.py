"""SQLAlchemy models for the store database. Migrations in store_api/migrations must match them
(an integration test compares the two)."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func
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
    # Synchronizer token (ADR-0004). Stored as-is: useless without the session cookie itself.
    csrf_token: Mapped[str] = mapped_column(String(43))
