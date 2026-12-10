"""orders.cart_id

Revision ID: 80620873d118
Revises: 44c59f07192c
Create Date: 2026-12-10 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "80620873d118"
down_revision: str | Sequence[str] | None = "44c59f07192c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # NOT NULL with no backfill: nothing creates orders before POST /cart/checkout (S2), so a
    # database with order rows here is a bug, and failing the migration is the right outcome.
    op.add_column("orders", sa.Column("cart_id", sa.Uuid(), nullable=False))
    op.create_foreign_key(
        "orders_cart_id_fkey", "orders", "carts", ["cart_id"], ["id"], ondelete="RESTRICT"
    )
    # Postgres doesn't index foreign keys; this serves "orders of this cart" and the RESTRICT check.
    op.create_index("orders_cart_id_idx", "orders", ["cart_id"])
    # Many attempts per cart, at most one live: declined and canceled orders are history.
    op.create_index(
        "orders_one_live_per_cart",
        "orders",
        ["cart_id"],
        unique=True,
        postgresql_where=sa.text("NOT status IN ('declined', 'canceled')"),
    )


def downgrade() -> None:
    op.drop_index("orders_one_live_per_cart", table_name="orders")
    op.drop_index("orders_cart_id_idx", table_name="orders")
    op.drop_constraint("orders_cart_id_fkey", "orders", type_="foreignkey")
    op.drop_column("orders", "cart_id")
