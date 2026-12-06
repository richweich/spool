"""carts and cart_items

Revision ID: 44c59f07192c
Revises: 1eb7fc9ced61
Create Date: 2026-12-05 16:40:26.634148

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "44c59f07192c"
down_revision: str | Sequence[str] | None = "1eb7fc9ced61"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OPEN = sa.text("status = 'open'")


def upgrade() -> None:
    op.create_table(
        "carts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("guest_token_hash", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(), server_default="open", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("num_nonnulls(user_id, guest_token_hash) = 1", name="carts_one_owner"),
        sa.CheckConstraint(
            "status IN ('open', 'checked_out', 'merged')", name="carts_status_valid"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    # Partial: closed carts stay as history, so only the open one per owner must be unique.
    op.create_index(
        "carts_one_open_per_user", "carts", ["user_id"], unique=True, postgresql_where=_OPEN
    )
    op.create_index(
        "carts_one_open_per_guest",
        "carts",
        ["guest_token_hash"],
        unique=True,
        postgresql_where=_OPEN,
    )

    op.create_table(
        "cart_items",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("cart_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("personalization", postgresql.JSONB(), nullable=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name="cart_items_quantity_positive"),
        sa.ForeignKeyConstraint(["cart_id"], ["carts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        # One line per (product, personalization); NULLS NOT DISTINCT so two plain lines of the
        # same product collide too. Leads with cart_id, so it also serves lookups by cart.
        sa.UniqueConstraint(
            "cart_id",
            "product_id",
            "personalization",
            name="cart_items_one_line_per_variant",
            postgresql_nulls_not_distinct=True,
        ),
    )


def downgrade() -> None:
    op.drop_table("cart_items")
    op.drop_index("carts_one_open_per_guest", table_name="carts")
    op.drop_index("carts_one_open_per_user", table_name="carts")
    op.drop_table("carts")
