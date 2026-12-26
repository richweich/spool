"""emails

Revision ID: 3f8b1d6e2a94
Revises: 9a4e2c7d1b38
Create Date: 2026-12-26 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3f8b1d6e2a94"
down_revision: str | Sequence[str] | None = "9a4e2c7d1b38"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "emails",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("send_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('order_confirmation')", name="emails_kind_valid"),
        sa.CheckConstraint("status IN ('pending', 'sent', 'failed')", name="emails_status_valid"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id", "kind", name="emails_order_id_kind_key"),
    )
    op.create_index(
        "emails_pending_idx",
        "emails",
        ["send_after"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index(
        "emails_pending_idx", table_name="emails", postgresql_where=sa.text("status = 'pending'")
    )
    op.drop_table("emails")
