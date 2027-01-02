"""reviews: one per order held for review, with its deadline and decision; audit actions for it

Revision ID: d7f2b8c4a196
Revises: c4e9a1b7d305
Create Date: 2027-01-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7f2b8c4a196"
down_revision: str | Sequence[str] | None = "c4e9a1b7d305"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reviews",
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decide_by", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decision", sa.String(), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('approve', 'reject')", name="reviews_decision_valid"
        ),
        sa.CheckConstraint(
            "(decision IS NULL) = (decided_at IS NULL)", name="reviews_decided_has_a_time"
        ),
        sa.CheckConstraint(
            "decided_by IS NULL OR decision IS NOT NULL", name="reviews_decided_by_only_decided"
        ),
        sa.CheckConstraint(
            "decided_by IS NOT NULL OR decision IS DISTINCT FROM 'approve'",
            name="reviews_only_a_person_approves",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="reviews_order_id_fkey", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name="reviews_decided_by_fkey", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("order_id", name="reviews_pkey"),
    )
    op.create_index(
        "reviews_open_decide_by_idx",
        "reviews",
        ["decide_by"],
        postgresql_where=sa.text("decision IS NULL"),
    )
    # Orders already in review (local databases only: nothing else has any yet). Their deadline
    # counts from when the money was held.
    op.execute(
        "INSERT INTO reviews (order_id, opened_at, decide_by)"
        " SELECT o.id, COALESCE(p.authorized_at, o.created_at),"
        " COALESCE(p.authorized_at, o.created_at) + interval '6 days'"
        " FROM orders o LEFT JOIN payments p ON p.order_id = o.id"
        " WHERE o.status = 'in_review'"
    )
    op.drop_constraint("audit_log_action_valid", "audit_log", type_="check")
    op.create_check_constraint(
        "audit_log_action_valid",
        "audit_log",
        "action IN ('gift_card.void', 'gift_card.resend', 'review.approve', 'review.reject')",
    )


def downgrade() -> None:
    # Fails if review actions were audited: the audit log is append-only.
    op.drop_constraint("audit_log_action_valid", "audit_log", type_="check")
    op.create_check_constraint(
        "audit_log_action_valid", "audit_log", "action IN ('gift_card.void', 'gift_card.resend')"
    )
    op.drop_index("reviews_open_decide_by_idx", table_name="reviews")
    op.drop_table("reviews")
