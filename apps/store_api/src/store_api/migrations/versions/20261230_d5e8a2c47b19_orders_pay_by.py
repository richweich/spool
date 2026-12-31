"""orders.pay_by: when the worker ends an order nobody paid (S4)

Revision ID: d5e8a2c47b19
Revises: b3d7f1a86c24
Create Date: 2026-12-30 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d5e8a2c47b19"
down_revision: str | Sequence[str] | None = "b3d7f1a86c24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("pay_by", sa.DateTime(timezone=True), nullable=True))
    # Orders from before: an hour, the default at the time. Unpaid ones are ended right away.
    op.execute("UPDATE orders SET pay_by = created_at + interval '1 hour'")
    op.alter_column("orders", "pay_by", nullable=False)
    op.create_index(
        "orders_unpaid_pay_by_idx",
        "orders",
        ["pay_by"],
        postgresql_where=sa.text("status IN ('pending_payment', 'requires_action')"),
    )


def downgrade() -> None:
    op.drop_index("orders_unpaid_pay_by_idx", table_name="orders")
    op.drop_column("orders", "pay_by")
