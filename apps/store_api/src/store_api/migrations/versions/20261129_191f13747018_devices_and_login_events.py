"""devices and login_events; device and IP on sessions

Revision ID: 191f13747018
Revises: 65e678ece05e
Create Date: 2026-11-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "191f13747018"
down_revision: str | Sequence[str] | None = "65e678ece05e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "devices",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "login_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("failure_reason", sa.String(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("email_hmac", sa.String(length=64), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.CheckConstraint("kind IN ('signup', 'login')", name="login_events_kind_valid"),
        sa.CheckConstraint(
            "failure_reason IN "
            "('unknown_email', 'wrong_password', 'account_disabled', 'email_taken')",
            name="login_events_failure_reason_valid",
        ),
        sa.CheckConstraint(
            "success = (failure_reason IS NULL)", name="login_events_success_has_no_reason"
        ),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "login_events_user_id_event_time_idx", "login_events", ["user_id", "event_time"]
    )
    op.create_index(
        "login_events_device_id_event_time_idx", "login_events", ["device_id", "event_time"]
    )
    # Existing sessions have no device and can't get one retroactively: drop them, so every user
    # logs in once more (as in the CSRF migration). On real data this would be announced first.
    op.execute("DELETE FROM sessions")
    op.add_column("sessions", sa.Column("device_id", sa.String(length=64), nullable=False))
    op.add_column("sessions", sa.Column("ip", postgresql.INET(), nullable=True))
    op.create_foreign_key(None, "sessions", "devices", ["device_id"], ["id"])


def downgrade() -> None:
    op.drop_constraint("sessions_device_id_fkey", "sessions", type_="foreignkey")
    op.drop_column("sessions", "ip")
    op.drop_column("sessions", "device_id")
    op.drop_index("login_events_device_id_event_time_idx", table_name="login_events")
    op.drop_index("login_events_user_id_event_time_idx", table_name="login_events")
    op.drop_table("login_events")
    op.drop_table("devices")
