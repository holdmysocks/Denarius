import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin

KIND_DRIFT = "drift"
KIND_SUGGESTION = "suggestion"


class SubscriptionDismissal(Base, UUIDMixin, TimestampMixin):
    """Something the subscription detector found that the household chose to hide.

    ``kind`` "suggestion": ``key`` is a detected subscription's key
    (``<payee>|<frequency>``), ``label`` the name it was shown under.
    ``kind`` "drift": ``key`` is ``<recurring item id>:<new amount>``, so a
    later change to yet another price is flagged again.

    Restoring soft-deletes the row; at most one live row exists per kind and key.
    """

    __tablename__ = "subscription_dismissals"
    __table_args__ = (
        Index(
            "uq_subscription_dismissals_kind_key",
            "kind",
            "key",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    key: Mapped[str] = mapped_column(String(300), nullable=False)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    recurring_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("recurring_items.id", ondelete="CASCADE"), nullable=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
