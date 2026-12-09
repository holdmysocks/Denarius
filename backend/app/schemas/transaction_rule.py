import uuid
from decimal import Decimal
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.transaction import TransactionType
from app.schemas.category import CategoryOut
from app.schemas.money import MAX_MONEY, PositiveMoney, TwoDecimalPlaces

MatchType = Literal["contains", "equals", "starts_with"]
RuleAmount = Annotated[Decimal, Field(ge=0, le=MAX_MONEY), TwoDecimalPlaces]
# The column is a 32-bit integer; an unbounded value overflowed it (HTTP 500).
# Priorities are list positions, so the ceiling only has to leave room for
# next_priority() to add one.
MAX_RULE_PRIORITY = 1_000_000
RulePriority = Annotated[int, Field(ge=0, le=MAX_RULE_PRIORITY)]


def _clean_pattern(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("pattern cannot be blank")
    return value


class RuleCreate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=100)
    match_type: MatchType = "contains"
    pattern: str = Field(max_length=255)
    amount_min: Optional[RuleAmount] = None
    amount_max: Optional[RuleAmount] = None
    category_id: uuid.UUID
    account_id: Optional[uuid.UUID] = None
    expense_account_id: Optional[uuid.UUID] = None
    # Omit to add the rule after the existing ones.
    priority: Optional[RulePriority] = None
    is_enabled: bool = True

    _pattern = field_validator("pattern")(_clean_pattern)

    @model_validator(mode="after")
    def check_range(self):
        if self.amount_min is not None and self.amount_max is not None and self.amount_min > self.amount_max:
            raise ValueError("amount_min cannot be greater than amount_max")
        return self


class RuleUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=100)
    match_type: Optional[MatchType] = None
    pattern: Optional[str] = Field(default=None, max_length=255)
    amount_min: Optional[RuleAmount] = None
    amount_max: Optional[RuleAmount] = None
    category_id: Optional[uuid.UUID] = None
    account_id: Optional[uuid.UUID] = None
    expense_account_id: Optional[uuid.UUID] = None
    priority: Optional[RulePriority] = None
    is_enabled: Optional[bool] = None

    @field_validator("pattern")
    @classmethod
    def _pattern(cls, value):
        return value if value is None else _clean_pattern(value)

    @model_validator(mode="after")
    def reject_null_for_required_fields(self):
        for field_name in ("match_type", "pattern", "category_id", "priority", "is_enabled"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class RuleOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: Optional[str]
    match_type: MatchType
    pattern: str
    amount_min: Optional[Decimal]
    amount_max: Optional[Decimal]
    category_id: uuid.UUID
    account_id: Optional[uuid.UUID]
    expense_account_id: Optional[uuid.UUID]
    priority: int
    is_enabled: bool
    category: Optional[CategoryOut] = None
    account_name: Optional[str] = None
    expense_account_name: Optional[str] = None


class RuleReorder(BaseModel):
    ids: list[uuid.UUID]


class RuleMatchRequest(BaseModel):
    description: str
    amount: Optional[PositiveMoney] = None
    type: TransactionType = TransactionType.expense


class RuleMatchOut(BaseModel):
    rule_id: uuid.UUID
    category_id: uuid.UUID
    account_id: Optional[uuid.UUID] = None
    expense_account_id: Optional[uuid.UUID] = None


class RuleApplyResult(BaseModel):
    # Uncategorised transactions a rule matches (preview) or was applied to.
    count: int
