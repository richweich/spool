"""blocklist: what a reviewer blocked, the source of truth for PayGuard's copy (ADR-0031)

Revision ID: a4c7e2f9b318
Revises: f6b1d8e3a257
Create Date: 2027-01-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4c7e2f9b318"
down_revision: str | Sequence[str] | None = "f6b1d8e3a257"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTIONS = "'gift_card.void', 'gift_card.resend', 'review.approve', 'review.reject'"


def upgrade() -> None:
    op.create_table(
        "blocklist",
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("value_hash", sa.String(length=64), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("added_by", sa.Uuid(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('card', 'device', 'user', 'address')", name="blocklist_kind_valid"
        ),
        sa.CheckConstraint(
            "(removed_at IS NULL) = (removed_by IS NULL)", name="blocklist_removed_by_someone"
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="blocklist_order_id_fkey", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["added_by"], ["users.id"], name="blocklist_added_by_fkey", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["removed_by"], ["users.id"], name="blocklist_removed_by_fkey", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="blocklist_pkey"),
    )
    op.create_index(
        "blocklist_active_key",
        "blocklist",
        ["kind", "value_hash"],
        unique=True,
        postgresql_where=sa.text("removed_at IS NULL"),
    )
    op.create_index("blocklist_order_id_idx", "blocklist", ["order_id"])
    # "kind:hash", the compaction key on store.blocklist. Widening a varchar rewrites nothing.
    op.alter_column(
        "outbox_events", "key", type_=sa.String(length=80), existing_type=sa.String(length=64)
    )
    op.drop_constraint("audit_log_action_valid", "audit_log", type_="check")
    op.create_check_constraint(
        "audit_log_action_valid",
        "audit_log",
        f"action IN ({_ACTIONS}, 'blocklist.add', 'blocklist.remove')",
    )


def downgrade() -> None:
    # Fails if blocklist actions were audited: the audit log is append-only.
    op.drop_constraint("audit_log_action_valid", "audit_log", type_="check")
    op.create_check_constraint("audit_log_action_valid", "audit_log", f"action IN ({_ACTIONS})")
    # Fails if a blocklist event is still in the outbox: its key is too long for 64.
    op.alter_column(
        "outbox_events", "key", type_=sa.String(length=64), existing_type=sa.String(length=80)
    )
    op.drop_index("blocklist_order_id_idx", table_name="blocklist")
    op.drop_index("blocklist_active_key", table_name="blocklist")
    op.drop_table("blocklist")
