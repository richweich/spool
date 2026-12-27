"""shipments: when the next move is due, when it shipped and arrived (S3 fulfillment simulator)

Revision ID: e91a4c7b2d60
Revises: c58f0d3e6b29
Create Date: 2026-12-27 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e91a4c7b2d60"
down_revision: str | Sequence[str] | None = "c58f0d3e6b29"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for name in ("next_move_at", "shipped_at", "delivered_at"):
        op.add_column("shipments", sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    # Until now nothing moved: paid orders' shipments are due since they were created, and
    # those of declined and canceled orders were left pending.
    op.execute(
        "UPDATE shipments s SET next_move_at = s.created_at FROM orders o"
        " WHERE o.id = s.order_id AND o.status = 'paid' AND s.status = 'pending'"
    )
    op.execute(
        "UPDATE shipments s SET status = 'canceled' FROM orders o"
        " WHERE o.id = s.order_id AND o.status IN ('declined', 'canceled')"
        " AND s.status = 'pending'"
    )
    op.create_check_constraint(
        "shipments_due_only_while_moving",
        "shipments",
        "next_move_at IS NULL OR status IN ('pending', 'processing', 'shipped')",
    )
    op.create_index(
        "shipments_due_idx",
        "shipments",
        ["next_move_at"],
        postgresql_where=sa.text("next_move_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("shipments_due_idx", table_name="shipments")
    op.drop_constraint("shipments_due_only_while_moving", "shipments", type_="check")
    for name in ("delivered_at", "shipped_at", "next_move_at"):
        op.drop_column("shipments", name)
