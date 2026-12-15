"""Database loaders that turn real data into inputs for the pure planning
engines (``projection``, ``planning_math``, ``scenario_engine``).

Everything here only reads.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.account import Account, AccountType
from app.models.budget import Budget
from app.models.category import Category
from app.models.extra_expense import ExtraExpense
from app.models.mortgage_detail import MortgageDetail
from app.models.planning import SinkingFund
from app.models.recurring_item import RecurringItem, RecurringType
from app.services.mortgage_service import _monthly_payment
from app.services.projection import (
    Flow,
    Projection,
    ProjectionAccount,
    first_low_crossings,
    project_daily,
)
from app.services.scenario_engine import (
    Loan,
    ScenarioAccount,
    baseline_forecast_flows,
    next_payment_date,
)
from app.utils.date_utils import first_of_month

LIQUID_TYPES = {AccountType.checking, AccountType.savings, AccountType.cash}
DEBT_TYPES = {AccountType.mortgage, AccountType.loan}

# How far ahead the hourly job looks for a low balance.
LOW_BALANCE_ALERT_DAYS = 30


def flow_from_item(item: RecurringItem) -> Flow:
    """Income adds to the account; bills and subscriptions take from it.

    The schedule runs from ``next_due_date`` alone: ``day_of_month`` is not
    read when a real item's due date advances, so it is not read here either.
    """
    sign = Decimal(1) if item.type == RecurringType.income else Decimal(-1)
    return Flow(
        id=str(item.id),
        name=item.name,
        account_id=str(item.account_id),
        amount=sign * abs(item.amount),
        first_date=item.next_due_date,
        frequency=item.frequency.value,
        kind=item.type.value,
        auto_post=bool(item.auto_post),
    )


async def load_accounts(db: AsyncSession) -> list[Account]:
    result = await db.execute(
        select(Account)
        .where(Account.is_active.is_(True), Account.deleted_at.is_(None))
        .order_by(Account.sort_order, Account.name)
    )
    return list(result.scalars().all())


async def load_recurring_flows(db: AsyncSession) -> list[Flow]:
    """Active recurring items on active accounts — the same set that posts."""
    result = await db.execute(
        select(RecurringItem)
        .join(Account, RecurringItem.account_id == Account.id)
        .where(
            RecurringItem.deleted_at.is_(None),
            RecurringItem.is_active.is_(True),
            Account.deleted_at.is_(None),
            Account.is_active.is_(True),
        )
    )
    return [flow_from_item(item) for item in result.scalars().all()]


async def load_fund_allocations(db: AsyncSession) -> list[tuple[str, Decimal]]:
    result = await db.execute(
        select(SinkingFund.account_id, SinkingFund.allocated_amount).where(
            SinkingFund.deleted_at.is_(None)
        )
    )
    return [(str(account_id), amount) for account_id, amount in result.all()]


def calendar_accounts(accounts: list[Account], flows: list[Flow]) -> list[ProjectionAccount]:
    """Liquid accounts, plus any other non-debt account a recurring item uses
    (a credit card, say). Only liquid accounts count towards the total."""
    used = {flow.account_id for flow in flows}
    out: list[ProjectionAccount] = []
    for account in accounts:
        liquid = account.type in LIQUID_TYPES
        if not liquid and (str(account.id) not in used or account.type in DEBT_TYPES):
            continue
        out.append(
            ProjectionAccount(
                id=str(account.id),
                name=account.name,
                balance=account.current_balance,
                low_threshold=account.low_balance_threshold,
                in_total=liquid,
            )
        )
    return out


def liquid_accounts(accounts: list[Account]) -> list[ProjectionAccount]:
    return [
        ProjectionAccount(str(a.id), a.name, a.current_balance, a.low_balance_threshold)
        for a in accounts
        if a.type in LIQUID_TYPES
    ]


def credit_card_accounts(accounts: list[Account]) -> list[ProjectionAccount]:
    return [
        ProjectionAccount(
            str(a.id), a.name, a.current_balance, a.low_balance_threshold, in_total=False
        )
        for a in accounts
        if a.type == AccountType.credit_card
    ]


async def build_calendar(
    db: AsyncSession, today: date, days: int
) -> tuple[Projection, list[Account]]:
    accounts = await load_accounts(db)
    flows = await load_recurring_flows(db)
    return project_daily(calendar_accounts(accounts, flows), flows, today, days), accounts


async def load_scenario_inputs(
    db: AsyncSession,
    today: date,
    *,
    include_extra_expenses: bool = False,
    include_budgets: bool = False,
    exclude_overlapping_budgets: bool = False,
) -> tuple[list[ScenarioAccount], list[Flow], list[Loan]]:
    accounts = await load_accounts(db)
    flows = await load_recurring_flows(db)
    details = {
        d.account_id: d for d in (await db.execute(select(MortgageDetail))).scalars().all()
    }
    scenario_accounts: list[ScenarioAccount] = []
    loans: list[Loan] = []
    for account in accounts:
        scenario_accounts.append(
            ScenarioAccount(
                str(account.id),
                account.name,
                account.type,
                account.current_balance,
                account.type in LIQUID_TYPES,
            )
        )
        detail = details.get(account.id)
        owed = abs(account.current_balance)
        if account.type in DEBT_TYPES and detail is not None and owed > 0:
            payment = (
                _monthly_payment(detail.original_principal, detail.interest_rate, detail.term_months)
                + detail.extra_payment
            )
            loans.append(
                Loan(
                    account_id=str(account.id),
                    name=account.name,
                    balance=owed,
                    annual_rate=detail.interest_rate,
                    payment=payment,
                    next_payment_date=next_payment_date(detail.start_date, today),
                )
            )

    if include_extra_expenses or include_budgets:
        target_account_id = next((a.id for a in scenario_accounts if a.liquid), None)
        if target_account_id is None:
            target_account_id = "__forecast_expenses__"
            scenario_accounts.append(
                ScenarioAccount(
                    target_account_id,
                    "Forecast expenses",
                    AccountType.cash,
                    Decimal("0.00"),
                    True,
                )
            )

        extra_tuples: list[tuple[str, str, Decimal, str]] = []
        if include_extra_expenses:
            extras = (
                await db.execute(
                    select(ExtraExpense).where(
                        ExtraExpense.deleted_at.is_(None),
                        ExtraExpense.is_active.is_(True),
                    )
                )
            ).scalars().all()
            extra_tuples = [
                (str(e.id), e.name, e.amount, e.frequency.value) for e in extras
            ]

        budget_tuples: list[tuple[str, str, str, Decimal]] = []
        expense_category_ids: set[str] = set()
        if include_budgets:
            if exclude_overlapping_budgets:
                cat_rows = await db.execute(
                    select(RecurringItem.category_id)
                    .join(Account, RecurringItem.account_id == Account.id)
                    .where(
                        RecurringItem.deleted_at.is_(None),
                        RecurringItem.is_active.is_(True),
                        RecurringItem.type != RecurringType.income,
                        RecurringItem.category_id.is_not(None),
                        Account.deleted_at.is_(None),
                        Account.is_active.is_(True),
                    )
                    .distinct()
                )
                expense_category_ids = {str(cid) for cid in cat_rows.scalars().all() if cid}

            budgets = (
                await db.execute(
                    select(Budget)
                    .options(selectinload(Budget.category))
                    .join(Category, Budget.category_id == Category.id)
                    .where(
                        Budget.month == first_of_month(today),
                        Category.deleted_at.is_(None),
                    )
                )
            ).scalars().all()
            budget_tuples = [
                (
                    str(b.id),
                    str(b.category_id),
                    b.category.name if b.category else "Uncategorized",
                    b.amount,
                )
                for b in budgets
            ]

        flows.extend(
            baseline_forecast_flows(
                target_account_id,
                today,
                extra_expenses=extra_tuples,
                budgets=budget_tuples,
                expense_category_ids=expense_category_ids,
                exclude_overlapping_budgets=exclude_overlapping_budgets,
            )
        )

    return scenario_accounts, flows, loans


def _money(amount: Decimal) -> str:
    return f"-${-amount:,.2f}" if amount < 0 else f"${amount:,.2f}"


async def low_balance_alerts(db: AsyncSession, today: date) -> list:
    """One alert per account whose projected balance will cross below its
    threshold on a future day.

    The dedupe key carries the crossing date, so ``notification_log`` sends
    each occurrence once. A crossing dated today is skipped: an overdue item
    is re-projected onto "today" every day and would otherwise re-alert daily.
    """
    from app.services.alert_service import Alert
    from app.services.push_service import PushMessage

    has_threshold = await db.scalar(
        select(Account.id)
        .where(
            Account.low_balance_threshold.is_not(None),
            Account.is_active.is_(True),
            Account.deleted_at.is_(None),
        )
        .limit(1)
    )
    if has_threshold is None:
        return []

    projection, _ = await build_calendar(db, today, LOW_BALANCE_ALERT_DAYS)
    alerts = []
    for crossing in first_low_crossings(projection):
        if crossing.date <= today:
            continue
        when = f"{crossing.date.strftime('%b')} {crossing.date.day}"
        alerts.append(
            Alert(
                key=f"lowbal:{crossing.account_id}:{crossing.date.isoformat()}",
                kind="low_balance",
                message=PushMessage(
                    title=f"{crossing.account_name} projected to drop below {_money(crossing.threshold)}",
                    body=f"{_money(crossing.balance)} on {when}",
                    url="/calendar",
                    tag=f"lowbal-{crossing.account_id}",
                ),
            )
        )
    return alerts
