"""risk_decisions: what decided each payment attempt (S6, ADR-0028)

Revision ID: a8d3e5f1c702
Revises: f2a9c6e1d473
Create Date: 2027-01-02 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a8d3e5f1c702"
down_revision: str | Sequence[str] | None = "f2a9c6e1d473"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "risk_decisions",
        sa.Column("id", sa.Uuid(), server_default=sa.func.gen_random_uuid(), primary_key=True),
        sa.Column(
            "order_id", sa.Uuid(), sa.ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("decision", sa.String(), nullable=False),
        sa.Column("score", sa.Float()),
        sa.Column("rules_fired", postgresql.JSONB(), nullable=False),
        sa.Column("reasons", postgresql.JSONB(), nullable=False),
        sa.Column("model_version", sa.String(100), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("fallback_used", sa.Boolean(), nullable=False),
        sa.Column("fallback_reason", sa.String()),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision IN ('allow', 'review', 'block')", name="risk_decisions_decision_valid"
        ),
        sa.CheckConstraint(
            "fallback_reason IN ('timeout', 'unavailable', 'error')",
            name="risk_decisions_fallback_reason_valid",
        ),
        sa.CheckConstraint(
            "fallback_used = (fallback_reason IS NOT NULL)", name="risk_decisions_fallback_reason"
        ),
        sa.UniqueConstraint("request_id", name="risk_decisions_request_id_key"),
    )
    op.create_index("risk_decisions_order_id_idx", "risk_decisions", ["order_id"])


def downgrade() -> None:
    op.drop_table("risk_decisions")
