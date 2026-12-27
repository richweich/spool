"""payments: canceled status (canceled at the provider before its order is replaced, ADR-0017)

Revision ID: 8d2f4b6a1c57
Revises: 5c1e7a3f9b20
Create Date: 2026-12-26 18:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "8d2f4b6a1c57"
down_revision: str | Sequence[str] | None = "5c1e7a3f9b20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("payments_status_valid", "payments", type_="check")
    op.create_check_constraint(
        "payments_status_valid",
        "payments",
        "status IN ('pending', 'requires_action', 'succeeded', 'declined', 'canceled')",
    )


def downgrade() -> None:
    # Fails if canceled payments exist: decide what they become before downgrading.
    op.drop_constraint("payments_status_valid", "payments", type_="check")
    op.create_check_constraint(
        "payments_status_valid",
        "payments",
        "status IN ('pending', 'requires_action', 'succeeded', 'declined')",
    )
