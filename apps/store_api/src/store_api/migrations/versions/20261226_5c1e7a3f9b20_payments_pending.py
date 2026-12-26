"""payments: pending status (saved before any card is charged, ADR-0015)

Revision ID: 5c1e7a3f9b20
Revises: 3f8b1d6e2a94
Create Date: 2026-12-26 14:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "5c1e7a3f9b20"
down_revision: str | Sequence[str] | None = "3f8b1d6e2a94"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("payments_status_valid", "payments", type_="check")
    op.create_check_constraint(
        "payments_status_valid",
        "payments",
        "status IN ('pending', 'requires_action', 'succeeded', 'declined')",
    )


def downgrade() -> None:
    # Fails if pending payments exist: decide what they become before downgrading.
    op.drop_constraint("payments_status_valid", "payments", type_="check")
    op.create_check_constraint(
        "payments_status_valid",
        "payments",
        "status IN ('requires_action', 'succeeded', 'declined')",
    )
