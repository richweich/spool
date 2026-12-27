"""shipments: kind (parcel or flowers) and the flowers' delivery date (ADR-0019)

Revision ID: c58f0d3e6b29
Revises: b47e9c2d5a18
Create Date: 2026-12-26 23:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c58f0d3e6b29"
down_revision: str | Sequence[str] | None = "b47e9c2d5a18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing shipments are parcels: orders so far had one shipment for everything, flowers
    # included, with no date. Accepted as history; new orders split (ADR-0019).
    op.add_column(
        "shipments",
        sa.Column("kind", sa.String(20), server_default="parcel", nullable=False),
    )
    op.add_column("shipments", sa.Column("delivery_date", sa.Date(), nullable=True))
    op.create_check_constraint("shipments_kind_valid", "shipments", "kind IN ('parcel', 'flowers')")
    op.create_check_constraint(
        "shipments_delivery_date_only_for_flowers",
        "shipments",
        "(kind = 'flowers') = (delivery_date IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("shipments_delivery_date_only_for_flowers", "shipments", type_="check")
    op.drop_constraint("shipments_kind_valid", "shipments", type_="check")
    op.drop_column("shipments", "delivery_date")
    op.drop_column("shipments", "kind")
