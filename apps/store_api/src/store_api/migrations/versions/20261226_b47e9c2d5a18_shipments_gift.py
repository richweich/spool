"""shipments: gift, gift message, hide prices (S3 gifting)

Revision ID: b47e9c2d5a18
Revises: 8d2f4b6a1c57
Create Date: 2026-12-26 22:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b47e9c2d5a18"
down_revision: str | Sequence[str] | None = "8d2f4b6a1c57"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing shipments went to the buyer: not gifts, which the defaults say.
    op.add_column(
        "shipments", sa.Column("is_gift", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column("shipments", sa.Column("gift_message", sa.String(250), nullable=True))
    op.add_column(
        "shipments",
        sa.Column("hide_prices", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_check_constraint(
        "shipments_gift_fields_only_on_gifts",
        "shipments",
        "is_gift OR (gift_message IS NULL AND NOT hide_prices)",
    )
    op.create_check_constraint(
        "shipments_gift_message_length",
        "shipments",
        "char_length(gift_message) BETWEEN 1 AND 250",
    )


def downgrade() -> None:
    op.drop_constraint("shipments_gift_message_length", "shipments", type_="check")
    op.drop_constraint("shipments_gift_fields_only_on_gifts", "shipments", type_="check")
    op.drop_column("shipments", "hide_prices")
    op.drop_column("shipments", "gift_message")
    op.drop_column("shipments", "is_gift")
