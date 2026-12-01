"""orders

Revision ID: 01237065e63e
Revises: 191f13747018
Create Date: 2026-12-01 15:42:38.229450

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "01237065e63e"
down_revision: str | Sequence[str] | None = "191f13747018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_STATUSES = (
    "'pending_payment', 'requires_action', 'in_review', 'paid', 'declined', 'canceled', "
    "'partially_refunded', 'refunded', 'disputed'"
)


def upgrade() -> None:
    op.create_table(
        "orders",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("subtotal_cents", sa.Integer(), nullable=False),
        sa.Column("shipping_cents", sa.Integer(), nullable=False),
        sa.Column("discount_cents", sa.Integer(), server_default="0", nullable=False),
        sa.Column("gift_card_cents", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total_cents", sa.Integer(), nullable=False),
        sa.Column("card_amount_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(), server_default="pending_payment", nullable=False),
        sa.Column("is_gift", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("promo_code", sa.String(), nullable=True),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "subtotal_cents >= 0 AND shipping_cents >= 0 AND discount_cents >= 0"
            " AND gift_card_cents >= 0 AND total_cents >= 0 AND card_amount_cents >= 0",
            name="orders_amounts_non_negative",
        ),
        sa.CheckConstraint(
            "total_cents = subtotal_cents + shipping_cents - discount_cents",
            name="orders_total_adds_up",
        ),
        sa.CheckConstraint(
            "gift_card_cents + card_amount_cents = total_cents", name="orders_total_is_paid"
        ),
        sa.CheckConstraint(
            "discount_cents <= subtotal_cents", name="orders_discount_within_subtotal"
        ),
        sa.CheckConstraint(f"status IN ({_STATUSES})", name="orders_status_valid"),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("orders_user_id_created_at_idx", "orders", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("orders_user_id_created_at_idx", table_name="orders")
    op.drop_table("orders")
