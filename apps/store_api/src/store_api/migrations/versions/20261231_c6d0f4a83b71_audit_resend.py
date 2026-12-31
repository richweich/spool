"""audit_log: an admin can send a gift card again (S4)

Revision ID: c6d0f4a83b71
Revises: e7b4c1d95a36
Create Date: 2026-12-31 09:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "c6d0f4a83b71"
down_revision: str | Sequence[str] | None = "e7b4c1d95a36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("audit_log_action_valid", "audit_log", type_="check")
    op.create_check_constraint(
        "audit_log_action_valid", "audit_log", "action IN ('gift_card.void', 'gift_card.resend')"
    )


def downgrade() -> None:
    # Fails while there are resends: the log is append-only, so they can't be dropped quietly.
    op.drop_constraint("audit_log_action_valid", "audit_log", type_="check")
    op.create_check_constraint(
        "audit_log_action_valid", "audit_log", "action IN ('gift_card.void')"
    )
