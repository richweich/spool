"""payments: `authorized` (manual capture, held for review) and authorized_at

Revision ID: c4e9a1b7d305
Revises: a8d3e5f1c702
Create Date: 2027-01-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4e9a1b7d305"
down_revision: str | Sequence[str] | None = "a8d3e5f1c702"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("payments_status_valid", "payments", type_="check")
    op.create_check_constraint(
        "payments_status_valid",
        "payments",
        "status IN ('pending', 'requires_action', 'authorized', 'succeeded', 'declined',"
        " 'canceled')",
    )
    op.add_column("payments", sa.Column("authorized_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    # Fails if authorized payments exist: decide what they become before downgrading.
    op.drop_column("payments", "authorized_at")
    op.drop_constraint("payments_status_valid", "payments", type_="check")
    op.create_check_constraint(
        "payments_status_valid",
        "payments",
        "status IN ('pending', 'requires_action', 'succeeded', 'declined', 'canceled')",
    )
