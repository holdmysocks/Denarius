"""Add auto-categorisation rules and split transactions

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-09 00:00:00.000000

Both tables are new and start empty, so existing transactions are untouched:
a transaction with no rows in transaction_splits keeps reporting under its
own category_id exactly as before.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "transaction_rules",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("name", sa.String(100), nullable=True),
        sa.Column("match_type", sa.String(20), nullable=False, server_default="contains"),
        sa.Column("pattern", sa.String(255), nullable=False),
        sa.Column("amount_min", sa.Numeric(15, 2), nullable=True),
        sa.Column("amount_max", sa.Numeric(15, 2), nullable=True),
        sa.Column("category_id", UUID(as_uuid=True), sa.ForeignKey("categories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", UUID(as_uuid=True), sa.ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("expense_account_id", UUID(as_uuid=True), sa.ForeignKey("expense_accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "match_type IN ('contains', 'equals', 'starts_with')", name="ck_transaction_rules_match_type"
        ),
    )
    op.create_index("ix_transaction_rules_category_id", "transaction_rules", ["category_id"])

    op.create_table(
        "transaction_splits",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("transaction_id", UUID(as_uuid=True), sa.ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category_id", UUID(as_uuid=True), sa.ForeignKey("categories.id", ondelete="SET NULL"), nullable=True),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("notes", sa.String(255), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("amount > 0", name="ck_transaction_splits_amount_positive"),
    )
    op.create_index("ix_transaction_splits_transaction_id", "transaction_splits", ["transaction_id"])
    op.create_index("ix_transaction_splits_category_id", "transaction_splits", ["category_id"])


def downgrade():
    # Split transactions keep category_id NULL, so after a downgrade they read
    # as uncategorised; their totals and account balances are unaffected.
    op.drop_index("ix_transaction_splits_category_id", table_name="transaction_splits")
    op.drop_index("ix_transaction_splits_transaction_id", table_name="transaction_splits")
    op.drop_table("transaction_splits")
    op.drop_index("ix_transaction_rules_category_id", table_name="transaction_rules")
    op.drop_table("transaction_rules")
