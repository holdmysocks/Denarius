"""Add subscription_dismissals: ignored subscription suggestions and dismissed price changes

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-09 00:00:00.000000
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "subscription_dismissals",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("key", sa.String(300), nullable=False),
        sa.Column("label", sa.String(255), nullable=True),
        sa.Column(
            "recurring_item_id",
            UUID(as_uuid=True),
            sa.ForeignKey("recurring_items.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "uq_subscription_dismissals_kind_key",
        "subscription_dismissals",
        ["kind", "key"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade():
    op.drop_index("uq_subscription_dismissals_kind_key", table_name="subscription_dismissals")
    op.drop_table("subscription_dismissals")
