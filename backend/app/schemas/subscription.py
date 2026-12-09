import uuid
from datetime import date as Date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.models.recurring_item import RecurringFrequency, RecurringType
from app.schemas.recurring_item import RecurringCreate


class PriceDriftOut(BaseModel):
    old_amount: float
    new_amount: float
    change: float
    percent_change: float
    annual_impact: float
    direction: Literal["increase", "decrease"]
    since_date: Date
    occurrences: int
    previous_amount: Optional[float] = None


class SubscriptionCostOut(BaseModel):
    id: uuid.UUID
    name: str
    type: RecurringType
    frequency: RecurringFrequency
    amount: float
    monthly_cost: float
    yearly_cost: float
    next_due_date: Date
    category_id: Optional[uuid.UUID] = None
    drift: Optional[PriceDriftOut] = None


class SubscriptionOverviewOut(BaseModel):
    total_monthly: float
    total_yearly: float
    drift_count: int
    items: list[SubscriptionCostOut]


class SubscriptionSuggestionOut(BaseModel):
    key: str
    name: str
    frequency: RecurringFrequency
    typical_amount: float
    last_amount: float
    last_date: Date
    next_expected_date: Date
    occurrences: int
    monthly_cost: float
    yearly_cost: float
    account_id: Optional[uuid.UUID] = None
    category_id: Optional[uuid.UUID] = None
    expense_account_id: Optional[uuid.UUID] = None
    # The usual category is once-per-month and already taken by another
    # recurring item, so it is left out of category_id.
    category_conflict: bool = False


class SuggestionKeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=300)


class SuggestionCreateIn(RecurringCreate):
    key: str = Field(min_length=1, max_length=300)


class DismissalOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    kind: str
    key: str
    label: Optional[str] = None
    recurring_item_id: Optional[uuid.UUID] = None
    created_at: datetime
