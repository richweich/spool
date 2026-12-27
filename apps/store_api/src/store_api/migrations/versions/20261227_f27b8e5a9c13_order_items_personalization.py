"""order_items: personalization, copied from the cart line (S3 engraving)

Revision ID: f27b8e5a9c13
Revises: e91a4c7b2d60
Create Date: 2026-12-27 13:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f27b8e5a9c13"
down_revision: str | Sequence[str] | None = "e91a4c7b2d60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("order_items", sa.Column("personalization", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("order_items", "personalization")
