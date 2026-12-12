"""payments

Revision ID: 5e1f0c3a7d92
Revises: 3b6b7faa4ff0
Create Date: 2026-12-13 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5e1f0c3a7d92"
down_revision: str | Sequence[str] | None = "3b6b7faa4ff0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("provider_payment_id", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("card_brand", sa.String(length=20), nullable=False),
        sa.Column("card_country", sa.String(length=2), nullable=True),
        sa.Column("card_funding", sa.String(length=20), nullable=True),
        sa.Column("card_fingerprint_hash", sa.String(length=64), nullable=True),
        sa.Column("decline_code", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("provider IN ('stripe', 'fake')", name="payments_provider_valid"),
        sa.CheckConstraint(
            "status IN ('requires_action', 'succeeded', 'declined')", name="payments_status_valid"
        ),
        sa.CheckConstraint("amount_cents > 0", name="payments_amount_positive"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id", name="payments_order_id_key"),
        sa.UniqueConstraint(
            "provider", "provider_payment_id", name="payments_provider_payment_id_key"
        ),
    )
    op.create_index("payments_card_fingerprint_hash_idx", "payments", ["card_fingerprint_hash"])


def downgrade() -> None:
    op.drop_table("payments")
