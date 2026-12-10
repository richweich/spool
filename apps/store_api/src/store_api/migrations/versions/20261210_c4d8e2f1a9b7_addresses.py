"""addresses

Revision ID: c4d8e2f1a9b7
Revises: 5b1e9c3a7d42
Create Date: 2026-12-10 20:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4d8e2f1a9b7"
down_revision: str | Sequence[str] | None = "5b1e9c3a7d42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen here on purpose: adding a country later is a new migration that replaces this CHECK.
_COUNTRIES = (
    "'US', 'CA', 'MX', 'GB', 'IE', 'FR', 'DE', 'NL', 'ES', 'IT', 'PH', 'JP', 'SG', 'IN', 'AU', 'BR'"
)


def upgrade() -> None:
    op.create_table(
        "addresses",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("line1", sa.String(length=200), nullable=False),
        sa.Column("line2", sa.String(length=200), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=False),
        sa.Column("region", sa.String(length=100), nullable=True),
        sa.Column("postal_code", sa.String(length=20), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("normalized_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"country IN ({_COUNTRIES})", name="addresses_country_supported"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("addresses_user_id_created_at_idx", "addresses", ["user_id", "created_at"])
    # "How many accounts ship to this address?" is an address-reuse feature (reshippers).
    op.create_index("addresses_normalized_hash_idx", "addresses", ["normalized_hash"])


def downgrade() -> None:
    op.drop_index("addresses_normalized_hash_idx", table_name="addresses")
    op.drop_index("addresses_user_id_created_at_idx", table_name="addresses")
    op.drop_table("addresses")
