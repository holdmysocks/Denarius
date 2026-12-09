"""Add sinking funds, what-if scenarios, low-balance thresholds and their push toggle

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-09 00:00:00.000000
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def _id():
    return sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _timestamps():
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def upgrade():
    op.create_table(
        "sinking_funds",
        _id(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("account_id", UUID(as_uuid=True), sa.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("target_amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("allocated_amount", sa.Numeric(15, 2), nullable=False, server_default="0"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("allocated_amount >= 0", name="ck_sinking_funds_allocated_nonnegative"),
        sa.CheckConstraint("target_amount > 0", name="ck_sinking_funds_target_positive"),
    )
    op.create_index("ix_sinking_funds_account_id", "sinking_funds", ["account_id"])

    op.create_table(
        "fund_contributions",
        _id(),
        sa.Column("fund_id", UUID(as_uuid=True), sa.ForeignKey("sinking_funds.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Numeric(15, 2), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("note", sa.String(255), nullable=True),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_fund_contributions_fund_id", "fund_contributions", ["fund_id"])

    op.create_table(
        "scenarios",
        _id(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("adjustments", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
    )

    # Nullable / defaulted, so existing accounts and users need no backfill.
    op.add_column("accounts", sa.Column("low_balance_threshold", sa.Numeric(15, 2), nullable=True))
    op.add_column("users", sa.Column("push_low_balance", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    op.drop_column("users", "push_low_balance")
    op.drop_column("accounts", "low_balance_threshold")
    op.drop_table("scenarios")
    op.drop_index("ix_fund_contributions_fund_id", table_name="fund_contributions")
    op.drop_table("fund_contributions")
    op.drop_index("ix_sinking_funds_account_id", table_name="sinking_funds")
    op.drop_table("sinking_funds")
    # Low-balance alerts leave rows other revisions do not know about.
    op.execute("DELETE FROM notification_log WHERE key LIKE 'lowbal:%'")
