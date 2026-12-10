"""promo_codes and carts.promo_code

Revision ID: 5b1e9c3a7d42
Revises: 80620873d118
Create Date: 2026-12-10 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5b1e9c3a7d42"
down_revision: str | Sequence[str] | None = "80620873d118"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "promo_codes",
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("percent_off", sa.Integer(), nullable=False),
        sa.Column("max_uses", sa.Integer(), nullable=True),
        sa.Column("used", sa.Integer(), server_default="0", nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("code = upper(code)", name="promo_codes_code_uppercase"),
        sa.CheckConstraint("percent_off BETWEEN 1 AND 100", name="promo_codes_percent_off_range"),
        sa.CheckConstraint(
            "max_uses IS NULL OR max_uses > 0", name="promo_codes_max_uses_positive"
        ),
        sa.CheckConstraint(
            "used >= 0 AND (max_uses IS NULL OR used <= max_uses)",
            name="promo_codes_used_within_max",
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from < valid_to",
            name="promo_codes_valid_window",
        ),
        sa.PrimaryKeyConstraint("code"),
    )
    op.add_column("carts", sa.Column("promo_code", sa.String(length=32), nullable=True))
    # SET NULL: retiring a code shouldn't need every cart that ever tried it to be edited first.
    op.create_foreign_key(
        "carts_promo_code_fkey",
        "carts",
        "promo_codes",
        ["promo_code"],
        ["code"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("carts_promo_code_fkey", "carts", type_="foreignkey")
    op.drop_column("carts", "promo_code")
    op.drop_table("promo_codes")
