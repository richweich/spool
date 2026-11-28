"""csrf token on sessions: synchronizer token per session (ADR-0004)

Revision ID: 65e678ece05e
Revises: c211adf3fb36
Create Date: 2026-11-27 21:54:29.117624

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "65e678ece05e"
down_revision: str | Sequence[str] | None = "c211adf3fb36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing sessions have no token and can't get one retroactively: drop them, so every
    # user logs in once more. Cheap now; on real data this would be announced first.
    op.execute("DELETE FROM sessions")
    op.add_column("sessions", sa.Column("csrf_token", sa.String(length=43), nullable=False))


def downgrade() -> None:
    op.drop_column("sessions", "csrf_token")
