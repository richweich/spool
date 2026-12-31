"""gift_card_lookups: who typed which gift card code, and the wrong ones (S4)

Revision ID: b3d7f1a86c24
Revises: 4c9e2a7f5d83
Create Date: 2026-12-30 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b3d7f1a86c24"
down_revision: str | Sequence[str] | None = "4c9e2a7f5d83"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gift_card_lookups",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("gift_card_id", sa.Uuid(), sa.ForeignKey("gift_cards.id", ondelete="CASCADE")),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("device_id", sa.String(), sa.ForeignKey("devices.id"), nullable=False),
        sa.Column("ip", postgresql.INET()),
        sa.CheckConstraint(
            "source IN ('balance', 'checkout')", name="gift_card_lookups_source_valid"
        ),
    )
    op.create_index(
        "gift_card_lookups_device_id_event_time_idx",
        "gift_card_lookups",
        ["device_id", "event_time"],
    )
    op.create_index("gift_card_lookups_gift_card_id_idx", "gift_card_lookups", ["gift_card_id"])


def downgrade() -> None:
    op.drop_table("gift_card_lookups")
