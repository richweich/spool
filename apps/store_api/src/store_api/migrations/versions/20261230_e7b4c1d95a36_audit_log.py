"""audit_log: what admins did; voided gift cards; emails that no longer go out (S4)

Revision ID: e7b4c1d95a36
Revises: d5e8a2c47b19
Create Date: 2026-12-30 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7b4c1d95a36"
down_revision: str | Sequence[str] | None = "d5e8a2c47b19"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "actor_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.CheckConstraint("action IN ('gift_card.void')", name="audit_log_action_valid"),
    )
    op.create_index("audit_log_target_id_idx", "audit_log", ["target_id"])
    # Append-only, like gift_card_ledger: a log its own subjects can edit proves nothing.
    op.execute(
        "CREATE FUNCTION audit_log_append_only() RETURNS trigger LANGUAGE plpgsql AS $$"
        " BEGIN RAISE EXCEPTION 'audit_log is append-only'; END $$"
    )
    op.execute(
        "CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log"
        " FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()"
    )
    op.add_column("gift_cards", sa.Column("voided_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        "gift_cards_voided_after_issue", "gift_cards", "voided_at IS NULL OR status = 'issued'"
    )
    op.drop_constraint("emails_status_valid", "emails", type_="check")
    op.create_check_constraint(
        "emails_status_valid", "emails", "status IN ('pending', 'sent', 'failed', 'canceled')"
    )


def downgrade() -> None:
    op.execute("UPDATE emails SET status = 'failed' WHERE status = 'canceled'")
    op.drop_constraint("emails_status_valid", "emails", type_="check")
    op.create_check_constraint(
        "emails_status_valid", "emails", "status IN ('pending', 'sent', 'failed')"
    )
    op.drop_constraint("gift_cards_voided_after_issue", "gift_cards", type_="check")
    op.drop_column("gift_cards", "voided_at")
    op.drop_table("audit_log")
    op.execute("DROP FUNCTION audit_log_append_only()")
