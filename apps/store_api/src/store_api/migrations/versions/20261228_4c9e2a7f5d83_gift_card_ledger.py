"""gift_card_ledger: append-only, one row per change of a card's balance (S4)

Revision ID: 4c9e2a7f5d83
Revises: 0a6d3f9e71b4
Create Date: 2026-12-28 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4c9e2a7f5d83"
down_revision: str | Sequence[str] | None = "0a6d3f9e71b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gift_card_ledger",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("gift_card_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('issue', 'reserve', 'release', 'spend', 'void')",
            name="gift_card_ledger_kind_valid",
        ),
        sa.CheckConstraint(
            "CASE WHEN kind IN ('issue', 'release') THEN amount_cents > 0"
            " ELSE amount_cents < 0 END",
            name="gift_card_ledger_sign_matches_kind",
        ),
        sa.CheckConstraint(
            "(kind IN ('reserve', 'release', 'spend')) = (order_id IS NOT NULL)",
            name="gift_card_ledger_order_when_paying",
        ),
        sa.ForeignKeyConstraint(["gift_card_id"], ["gift_cards.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("gift_card_ledger_card_idx", "gift_card_ledger", ["gift_card_id"])
    op.create_index("gift_card_ledger_order_idx", "gift_card_ledger", ["order_id"])
    op.create_index(
        "gift_card_ledger_issued_once",
        "gift_card_ledger",
        ["gift_card_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'issue'"),
    )
    # Append-only, whoever is asking: a mistake is corrected with another entry.
    op.execute(
        "CREATE FUNCTION gift_card_ledger_append_only() RETURNS trigger LANGUAGE plpgsql AS $$"
        " BEGIN RAISE EXCEPTION 'gift_card_ledger is append-only: add an entry instead'; END $$"
    )
    op.execute(
        "CREATE TRIGGER gift_card_ledger_append_only BEFORE UPDATE OR DELETE ON gift_card_ledger"
        " FOR EACH ROW EXECUTE FUNCTION gift_card_ledger_append_only()"
    )
    # Cards issued before the ledger existed; none could be spent yet.
    op.execute(
        "INSERT INTO gift_card_ledger (gift_card_id, kind, amount_cents, at)"
        " SELECT id, 'issue', initial_cents, issued_at FROM gift_cards WHERE status = 'issued'"
    )


def downgrade() -> None:
    op.drop_table("gift_card_ledger")
    op.execute("DROP FUNCTION gift_card_ledger_append_only()")
