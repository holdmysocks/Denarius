import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from sqlalchemy import Boolean, Date, DateTime, Enum, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.models.base import Base, UUIDMixin, TimestampMixin


class TransactionType(str, enum.Enum):
    income = "income"
    expense = "expense"
    transfer = "transfer"


class Transaction(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "transactions"

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    transfer_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    recurring_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("recurring_items.id", ondelete="SET NULL"), nullable=True
    )
    expense_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("expense_accounts.id", ondelete="SET NULL"), nullable=True
    )
    paired_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    type: Mapped[TransactionType] = mapped_column(
        Enum(TransactionType, name="transaction_type"), nullable=False
    )
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    account: Mapped["Account"] = relationship("Account", foreign_keys=[account_id])
    category: Mapped["Category"] = relationship("Category")
    creator: Mapped["User"] = relationship("User")
    recurring_item: Mapped["RecurringItem | None"] = relationship("RecurringItem", foreign_keys=[recurring_item_id], lazy="noload")
    expense_account: Mapped["ExpenseAccount | None"] = relationship("ExpenseAccount", foreign_keys=[expense_account_id], lazy="noload")
    # A split transaction keeps category_id NULL and lists its categories here;
    # the amounts always sum to ``amount``.
    splits: Mapped[list["TransactionSplit"]] = relationship(
        "TransactionSplit",
        back_populates="transaction",
        cascade="all, delete-orphan",
        order_by="TransactionSplit.sort_order",
        lazy="selectin",
    )

    @property
    def account_name(self) -> str | None:
        return self.account.name if self.account else None

    @property
    def account_color(self) -> str | None:
        return self.account.color if self.account else None

    @property
    def expense_account_name(self) -> str | None:
        return self.expense_account.name if self.expense_account else None

    @property
    def expense_account_color(self) -> str | None:
        return self.expense_account.color if self.expense_account else None


class TransactionSplit(Base, UUIDMixin, TimestampMixin):
    """One category's share of a split transaction.

    Splits are owned by their transaction (which carries the soft delete), so
    they are replaced wholesale on edit and removed with it.
    """

    __tablename__ = "transaction_splits"

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    notes: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    transaction: Mapped["Transaction"] = relationship("Transaction", back_populates="splits")
    category: Mapped["Category | None"] = relationship("Category", lazy="selectin")
