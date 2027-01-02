"""emails: `order_not_confirmed`, to a customer whose order a review canceled

Revision ID: e3a9c5d2f814
Revises: d7f2b8c4a196
Create Date: 2027-01-02

"""

from collections.abc import Sequence

from alembic import op

revision: str = "e3a9c5d2f814"
down_revision: str | Sequence[str] | None = "d7f2b8c4a196"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("emails_kind_valid", "emails", type_="check")
    op.create_check_constraint(
        "emails_kind_valid",
        "emails",
        "kind IN ('order_confirmation', 'gift_card', 'order_not_confirmed')",
    )


def downgrade() -> None:
    # Fails if such emails exist: decide what they become before downgrading.
    op.drop_constraint("emails_kind_valid", "emails", type_="check")
    op.create_check_constraint(
        "emails_kind_valid", "emails", "kind IN ('order_confirmation', 'gift_card')"
    )
