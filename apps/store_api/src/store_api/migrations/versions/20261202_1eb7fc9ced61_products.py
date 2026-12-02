"""products: the catalog (rows come from store-api-seed, not from migrations)

Revision ID: 1eb7fc9ced61
Revises: 01237065e63e
Create Date: 2026-12-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "1eb7fc9ced61"
down_revision: str | Sequence[str] | None = "01237065e63e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copy of catalog.CATEGORY_SLUGS at this revision: a migration must not change meaning
# when the code it would import changes later. A new category means a new migration.
_CATEGORIES = (
    "'keepsakes', 'voice-plushies', 'distance-lamps', 'flowers', 'care-packages', 'gift-cards'"
)


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("price_cents", sa.Integer(), nullable=False),
        sa.Column("is_pair", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("personalization", sa.String(), server_default="none", nullable=False),
        sa.Column("fulfillment", sa.String(), nullable=False),
        sa.Column("image", sa.String(length=300), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(f"category IN ({_CATEGORIES})", name="products_category_valid"),
        sa.CheckConstraint(
            "personalization IN ('none', 'engraving', 'voice')",
            name="products_personalization_valid",
        ),
        sa.CheckConstraint(
            "fulfillment IN ('ship', 'flowers', 'digital')", name="products_fulfillment_valid"
        ),
        sa.CheckConstraint("price_cents > 0", name="products_price_positive"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
    )
    # Partial: the catalog only ever lists active products.
    op.create_index(
        "products_category_idx", "products", ["category"], postgresql_where=sa.text("active")
    )


def downgrade() -> None:
    op.drop_index("products_category_idx", table_name="products")
    op.drop_table("products")
