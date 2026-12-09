import uuid
from datetime import date
from decimal import Decimal
from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator
from app.models.transaction import TransactionType
from app.schemas.category import CategoryOut
from app.schemas.money import PositiveMoney


class RecurringItemRef(BaseModel):
    model_config = {"from_attributes": True}
    type: str




class SplitIn(BaseModel):
    category_id: uuid.UUID
    amount: PositiveMoney
    notes: Optional[str] = Field(default=None, max_length=255)


class SplitOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    category_id: Optional[uuid.UUID]
    amount: Decimal
    notes: Optional[str] = None
    category: Optional[CategoryOut] = None


def validate_splits(splits: list[SplitIn], total: Decimal) -> None:
    """A split needs at least two parts that add up to the transaction total."""
    if len(splits) < 2:
        raise ValueError("A split needs at least two categories")
    if sum((s.amount for s in splits), Decimal("0")) != total:
        raise ValueError("Split amounts must add up to the transaction amount")


class TransactionCreate(BaseModel):
    account_id: uuid.UUID
    category_id: Optional[uuid.UUID] = None
    transfer_account_id: Optional[uuid.UUID] = None
    expense_account_id: Optional[uuid.UUID] = None
    amount: PositiveMoney
    type: TransactionType
    description: Optional[str] = None
    notes: Optional[str] = None
    date: date
    once_per_month_override: Optional[Literal["extra_payment", "next_month_payment"]] = None
    # Two or more parts summing to ``amount``; category_id must then be empty.
    splits: Optional[list[SplitIn]] = None

    @model_validator(mode="after")
    def check_splits(self):
        if self.splits:
            if self.type == TransactionType.transfer:
                raise ValueError("Transfers cannot be split")
            if self.category_id is not None:
                raise ValueError("A split transaction cannot also have a single category")
            validate_splits(self.splits, self.amount)
        return self


# Alias to avoid Python naming conflict: the field name 'date' would shadow
# the 'date' type from datetime when the field has a default of None.
_Date = date


class TransactionUpdate(BaseModel):
    account_id: Optional[uuid.UUID] = None
    category_id: Optional[uuid.UUID] = None
    expense_account_id: Optional[uuid.UUID] = None
    amount: Optional[PositiveMoney] = None
    type: Optional[TransactionType] = None
    description: Optional[str] = None
    notes: Optional[str] = None
    date: Optional[_Date] = None
    once_per_month_override: Optional[Literal["extra_payment", "next_month_payment"]] = None
    # Omit to leave splits alone; null or [] removes them; a list replaces them.
    splits: Optional[list[SplitIn]] = None

    @model_validator(mode="after")
    def reject_null_for_required_transaction_fields(self):
        """Allow nullable fields to be cleared without nulling database-required fields."""
        required_fields = ("account_id", "amount", "type", "date")
        for field_name in required_fields:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class TransactionOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    account_id: uuid.UUID
    category_id: Optional[uuid.UUID]
    transfer_account_id: Optional[uuid.UUID]
    recurring_item_id: Optional[uuid.UUID]
    expense_account_id: Optional[uuid.UUID] = None
    paired_transaction_id: Optional[uuid.UUID] = None
    amount: Decimal
    type: TransactionType
    description: Optional[str]
    notes: Optional[str]
    date: date
    category: Optional[CategoryOut] = None
    recurring_item: Optional[RecurringItemRef] = None
    account_name: Optional[str] = None
    account_color: Optional[str] = None
    expense_account_name: Optional[str] = None
    expense_account_color: Optional[str] = None
    splits: list[SplitOut] = []


class PayeeSuggestion(BaseModel):
    """A previously used description with what it was last filed under."""

    description: str
    type: TransactionType
    category_id: Optional[uuid.UUID] = None
    # Null when the account last used has since been deleted or deactivated.
    account_id: Optional[uuid.UUID] = None
    expense_account_id: Optional[uuid.UUID] = None
    last_used: date


class BulkDeleteRequest(BaseModel):
    ids: list[uuid.UUID]
