import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDMixin

MATCH_TYPES = ("contains", "equals", "starts_with")


class TransactionRule(Base, UUIDMixin, TimestampMixin):
    """Auto-categorisation rule: description (payee) match, optional amount
    range -> category, optionally an account and expense account.

    A rule applies to transactions of its category's type. Lower ``priority``
    wins when several rules match.
    """

    __tablename__ = "transaction_rules"

    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    match_type: Mapped[str] = mapped_column(String(20), nullable=False, default="contains")
    pattern: Mapped[str] = mapped_column(String(255), nullable=False)
    amount_min: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)
    amount_max: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    expense_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("expense_accounts.id", ondelete="SET NULL"), nullable=True
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    category: Mapped["Category"] = relationship("Category", lazy="selectin")
    account: Mapped["Account | None"] = relationship("Account", lazy="selectin")
    expense_account: Mapped["ExpenseAccount | None"] = relationship("ExpenseAccount", lazy="selectin")

    @property
    def account_name(self) -> str | None:
        return self.account.name if self.account else None

    @property
    def expense_account_name(self) -> str | None:
        return self.expense_account.name if self.expense_account else None
