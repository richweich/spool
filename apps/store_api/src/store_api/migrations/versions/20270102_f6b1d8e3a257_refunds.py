"""refunds: one row per refund the provider made on a card payment

Revision ID: f6b1d8e3a257
Revises: e3a9c5d2f814
Create Date: 2027-01-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6b1d8e3a257"
down_revision: str | Sequence[str] | None = "e3a9c5d2f814"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "refunds",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("provider_refund_id", sa.String(length=255), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount_cents > 0", name="refunds_amount_positive"),
        sa.ForeignKeyConstraint(
            ["payment_id"], ["payments.id"], name="refunds_payment_id_fkey", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="refunds_pkey"),
        sa.UniqueConstraint("provider_refund_id", name="refunds_provider_refund_id_key"),
    )
    op.create_index("refunds_payment_id_idx", "refunds", ["payment_id"])


def downgrade() -> None:
    op.drop_index("refunds_payment_id_idx", table_name="refunds")
    op.drop_table("refunds")
