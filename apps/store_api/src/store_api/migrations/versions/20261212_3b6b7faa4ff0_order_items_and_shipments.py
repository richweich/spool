"""order_items and shipments

Revision ID: 3b6b7faa4ff0
Revises: c4d8e2f1a9b7
Create Date: 2026-12-12 10:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3b6b7faa4ff0"
down_revision: str | Sequence[str] | None = "c4d8e2f1a9b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen here on purpose, as in the addresses migration: a new country is a new migration.
_COUNTRIES = (
    "'US', 'CA', 'MX', 'GB', 'IE', 'FR', 'DE', 'NL', 'ES', 'IT', 'PH', 'JP', 'SG', 'IN', 'AU', 'BR'"
)
_SHIPMENT_STATUSES = "'pending', 'on_hold', 'processing', 'shipped', 'delivered', 'canceled'"


def upgrade() -> None:
    op.create_table(
        "shipments",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("recipient_name", sa.String(length=100), nullable=False),
        sa.Column("line1", sa.String(length=200), nullable=False),
        sa.Column("line2", sa.String(length=200), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=False),
        sa.Column("region", sa.String(length=100), nullable=True),
        sa.Column("postal_code", sa.String(length=20), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("address_hash", sa.String(length=64), nullable=False),
        sa.Column("shipping_cents", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"country IN ({_COUNTRIES})", name="shipments_country_supported"),
        sa.CheckConstraint("shipping_cents >= 0", name="shipments_shipping_non_negative"),
        sa.CheckConstraint(f"status IN ({_SHIPMENT_STATUSES})", name="shipments_status_valid"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "order_id", name="shipments_id_order_id_key"),
    )
    op.create_index("shipments_order_id_idx", "shipments", ["order_id"])
    op.create_index("shipments_address_hash_idx", "shipments", ["address_hash"])

    op.create_table(
        "order_items",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_cents", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity > 0", name="order_items_quantity_positive"),
        sa.CheckConstraint("unit_price_cents >= 0", name="order_items_unit_price_non_negative"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="RESTRICT"),
        # MATCH SIMPLE (the default): a null shipment_id skips the check, for e-gift cards (S4).
        sa.ForeignKeyConstraint(
            ["shipment_id", "order_id"],
            ["shipments.id", "shipments.order_id"],
            name="order_items_shipment_same_order_fkey",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("order_items_order_id_idx", "order_items", ["order_id"])
    op.create_index("order_items_shipment_id_idx", "order_items", ["shipment_id"])


def downgrade() -> None:
    op.drop_table("order_items")
    op.drop_table("shipments")
