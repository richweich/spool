"""baseline: empty starting point of the store schema; tables arrive in later revisions

Revision ID: 5ae2d17abbc5
Revises:
Create Date: 2026-11-19 09:28:38.434434

"""

from collections.abc import Sequence

revision: str = "5ae2d17abbc5"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
