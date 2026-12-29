"""gift_cards, and their emails (S4)

Revision ID: 0a6d3f9e71b4
Revises: f27b8e5a9c13
Create Date: 2026-12-28 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0a6d3f9e71b4"
down_revision: str | Sequence[str] | None = "f27b8e5a9c13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gift_cards",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("initial_cents", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), server_default="pending", nullable=False),
        sa.Column("recipient_email", sa.String(length=320), nullable=False),
        sa.Column("sender_name", sa.String(length=60), nullable=False),
        sa.Column("message", sa.String(length=250), nullable=True),
        sa.Column("send_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("code_hash", sa.String(length=64), nullable=True),
        sa.Column("code_last4", sa.String(length=4), nullable=True),
        sa.CheckConstraint("initial_cents > 0", name="gift_cards_initial_positive"),
        sa.CheckConstraint(
            "status IN ('pending', 'scheduled', 'issued', 'canceled')",
            name="gift_cards_status_valid",
        ),
        sa.CheckConstraint(
            "(status IN ('pending', 'scheduled', 'canceled')) = (code_hash IS NULL)",
            name="gift_cards_code_only_once_issued",
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code_hash", name="gift_cards_code_hash_key"),
    )
    op.create_index("gift_cards_order_id_idx", "gift_cards", ["order_id"])

    op.add_column("emails", sa.Column("gift_card_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "emails_gift_card_id_fkey",
        "emails",
        "gift_cards",
        ["gift_card_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint("emails_kind_valid", "emails", type_="check")
    op.create_check_constraint(
        "emails_kind_valid", "emails", "kind IN ('order_confirmation', 'gift_card')"
    )
    op.create_check_constraint(
        "emails_gift_card_has_its_card",
        "emails",
        "(kind = 'gift_card') = (gift_card_id IS NOT NULL)",
    )
    op.drop_constraint("emails_order_id_kind_key", "emails", type_="unique")
    op.create_unique_constraint(
        "emails_one_of_each",
        "emails",
        ["order_id", "kind", "gift_card_id"],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.execute("DELETE FROM emails WHERE kind = 'gift_card'")
    op.drop_constraint("emails_one_of_each", "emails", type_="unique")
    op.create_unique_constraint("emails_order_id_kind_key", "emails", ["order_id", "kind"])
    op.drop_constraint("emails_gift_card_has_its_card", "emails", type_="check")
    op.drop_constraint("emails_kind_valid", "emails", type_="check")
    op.create_check_constraint("emails_kind_valid", "emails", "kind IN ('order_confirmation')")
    op.drop_constraint("emails_gift_card_id_fkey", "emails", type_="foreignkey")
    op.drop_column("emails", "gift_card_id")
    op.drop_index("gift_cards_order_id_idx", table_name="gift_cards")
    op.drop_table("gift_cards")
