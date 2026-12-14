import uuid
from datetime import date as Date
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field, model_validator

from app.schemas.money import MAX_MONEY, PositiveMoney, TwoDecimalPlaces

NonNegativeMoney = Annotated[Decimal, Field(ge=0, le=MAX_MONEY), TwoDecimalPlaces]
SignedMoney = Annotated[Decimal, Field(ge=-MAX_MONEY, le=MAX_MONEY), TwoDecimalPlaces]
Name = Annotated[str, Field(min_length=1, max_length=100)]
Frequency = Literal["weekly", "biweekly", "monthly", "quarterly", "semiannually", "annually"]

# ── Sinking funds ────────────────────────────────────────────────────────────

FundStatus = Literal["complete", "no_deadline", "overdue", "on_track", "behind"]


class FundCreate(BaseModel):
    name: Name
    account_id: uuid.UUID
    target_amount: PositiveMoney
    target_date: Optional[Date] = None
    initial_allocation: NonNegativeMoney = Decimal("0.00")
    notes: Optional[str] = None


class FundUpdate(BaseModel):
    name: Optional[Name] = None
    account_id: Optional[uuid.UUID] = None
    target_amount: Optional[PositiveMoney] = None
    target_date: Optional[Date] = None
    notes: Optional[str] = None

    @model_validator(mode="after")
    def reject_null_for_required_fields(self):
        for field_name in ("name", "account_id", "target_amount"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class FundOut(BaseModel):
    id: uuid.UUID
    name: str
    account_id: uuid.UUID
    account_name: str
    target_amount: Decimal
    target_date: Optional[Date]
    start_date: Date
    allocated_amount: Decimal
    notes: Optional[str]
    remaining: Decimal
    progress_percent: float
    # None without a target date.
    required_monthly: Optional[Decimal]
    contributions_left: Optional[int]
    expected_allocation: Optional[Decimal]
    status: FundStatus


class FundAccountSummary(BaseModel):
    account_id: uuid.UUID
    account_name: str
    balance: Decimal
    allocated: Decimal
    unallocated: Decimal
    # More is earmarked than the account actually holds.
    over_allocated: bool


class FundsOverview(BaseModel):
    as_of: Date
    funds: list[FundOut]
    accounts: list[FundAccountSummary]
    total_allocated: Decimal
    total_target: Decimal


class ContributionCreate(BaseModel):
    kind: Literal["allocate", "withdraw"] = "allocate"
    amount: PositiveMoney
    date: Optional[Date] = None
    note: Optional[str] = Field(default=None, max_length=255)


class ContributionOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    fund_id: uuid.UUID
    # Positive = allocated, negative = withdrawn.
    amount: Decimal
    date: Date
    note: Optional[str]
    created_at: datetime


# ── Safe to spend ────────────────────────────────────────────────────────────


class SafeToSpendBill(BaseModel):
    name: str
    account_id: str
    date: Date
    amount: float


class SafeToSpendOut(BaseModel):
    as_of: Date
    amount: float
    liquid_balance: float
    fund_allocations: float
    upcoming_bills: float
    credit_card_due: float
    include_credit_cards: bool
    next_income_date: Optional[Date]
    window_end: Date
    bills: list[SafeToSpendBill]
    formula: str


# ── Cash-flow calendar ───────────────────────────────────────────────────────


class CalendarEvent(BaseModel):
    id: str
    name: str
    account_id: str
    # Signed: positive in, negative out.
    amount: float
    kind: str


class CalendarAccountDay(BaseModel):
    inflow: float
    outflow: float
    balance: float
    is_low: bool


class CalendarDay(BaseModel):
    date: Date
    inflow: float
    outflow: float
    balance: float
    is_low: bool
    accounts: dict[str, CalendarAccountDay]
    events: list[CalendarEvent]


class CalendarAccount(BaseModel):
    id: str
    name: str
    type: str
    color: str
    start_balance: float
    low_balance_threshold: Optional[float]
    in_total: bool
    min_balance: float
    min_balance_date: Date
    first_low_date: Optional[Date]


class CalendarOut(BaseModel):
    start: Date
    end: Date
    start_balance: float
    min_balance: float
    min_balance_date: Date
    accounts: list[CalendarAccount]
    days: list[CalendarDay]


class ThresholdIn(BaseModel):
    # null clears the threshold.
    threshold: Optional[SignedMoney] = None


class ThresholdOut(BaseModel):
    account_id: uuid.UUID
    threshold: Optional[Decimal]


# ── What-if scenarios ────────────────────────────────────────────────────────


class IncomeChange(BaseModel):
    """A recurring item pays a different amount from ``start_date`` on."""

    type: Literal["income_change"]
    recurring_item_id: uuid.UUID
    new_amount: NonNegativeMoney
    start_date: Date


class RemoveRecurring(BaseModel):
    type: Literal["remove_recurring"]
    recurring_item_id: uuid.UUID
    # Defaults to today.
    start_date: Optional[Date] = None


class OneOff(BaseModel):
    type: Literal["one_off"]
    name: Name
    account_id: uuid.UUID
    amount: PositiveMoney
    direction: Literal["expense", "income"] = "expense"
    date: Date


class AddRecurring(BaseModel):
    type: Literal["add_recurring"]
    name: Name
    account_id: uuid.UUID
    amount: PositiveMoney
    direction: Literal["expense", "income"] = "expense"
    frequency: Frequency = "monthly"
    start_date: Date
    end_date: Optional[Date] = None

    @model_validator(mode="after")
    def end_not_before_start(self):
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("end_date cannot be before start_date")
        return self


class ExtraLoanPayment(BaseModel):
    type: Literal["extra_loan_payment"]
    loan_account_id: uuid.UUID
    amount: PositiveMoney
    frequency: Literal["once", "monthly"] = "monthly"
    start_date: Date
    # Cash account the extra is paid from; omit to leave cash untouched.
    source_account_id: Optional[uuid.UUID] = None


Adjustment = Annotated[
    Union[IncomeChange, RemoveRecurring, OneOff, AddRecurring, ExtraLoanPayment],
    Field(discriminator="type"),
]
Adjustments = Annotated[list[Adjustment], Field(max_length=50)]


class ScenarioCreate(BaseModel):
    name: Name
    description: Optional[str] = None
    adjustments: Adjustments = []


class ScenarioUpdate(BaseModel):
    name: Optional[Name] = None
    description: Optional[str] = None
    adjustments: Optional[Adjustments] = None

    @model_validator(mode="after")
    def reject_null_for_required_fields(self):
        for field_name in ("name", "adjustments"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


class ScenarioOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    description: Optional[str]
    adjustments: list[Adjustment]


class ProjectIn(BaseModel):
    adjustments: Adjustments = []
    months: int = Field(default=12, ge=1, le=120)
    include_extra_expenses: bool = False
    include_budgets: bool = False
    exclude_overlapping_budgets: bool = False


class ProjectPoint(BaseModel):
    date: Date
    baseline_liquid: float
    scenario_liquid: float
    baseline_net_worth: float
    scenario_net_worth: float


class ProjectLoan(BaseModel):
    account_id: str
    name: str
    baseline_payoff_date: Optional[Date]
    scenario_payoff_date: Optional[Date]
    months_saved: int
    baseline_interest: float
    scenario_interest: float
    interest_saved: float


class ProjectSummary(BaseModel):
    liquid_baseline: float
    liquid_scenario: float
    liquid_delta: float
    net_worth_baseline: float
    net_worth_scenario: float
    net_worth_delta: float
    min_liquid_baseline: float
    min_liquid_baseline_date: Date
    min_liquid_scenario: float
    min_liquid_scenario_date: Date


class ProjectOut(BaseModel):
    start: Date
    end: Date
    months: int
    points: list[ProjectPoint]
    summary: ProjectSummary
    loans: list[ProjectLoan]
