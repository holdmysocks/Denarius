import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user, get_db
from app.models.account import Account
from app.models.user import User
from app.schemas.planning import (
    CalendarAccount,
    CalendarAccountDay,
    CalendarDay,
    CalendarEvent,
    CalendarOut,
    SafeToSpendBill,
    SafeToSpendOut,
    ThresholdIn,
    ThresholdOut,
)
from app.services.planning_data import (
    build_calendar,
    credit_card_accounts,
    liquid_accounts,
    load_accounts,
    load_fund_allocations,
    load_recurring_flows,
)
from app.services.planning_math import SAFE_TO_SPEND_WINDOW_DAYS, safe_to_spend
from app.services.projection import Projection
from app.utils.app_date import get_app_date

router = APIRouter(prefix="/cashflow", tags=["cash flow"])

SAFE_TO_SPEND_FORMULA = (
    "Safe to spend = balances of your checking, savings and cash accounts "
    "− money earmarked in sinking funds held in those accounts "
    "(per account, never more than that account holds) "
    "− bills and subscriptions due from today up to your next income date "
    "(overdue ones included; income due today or overdue does not count as the next income; "
    "if no income is scheduled in the next "
    f"{SAFE_TO_SPEND_WINDOW_DAYS} days, bills due in the next {SAFE_TO_SPEND_WINDOW_DAYS} days)."
)

SAFE_TO_SPEND_FORMULA_WITH_CARDS = (
    "Safe to spend = balances of your checking, savings and cash accounts "
    "− money earmarked in sinking funds held in those accounts "
    "(per account, never more than that account holds) "
    "− current balances owed on your active credit cards "
    "− bills and subscriptions due from today up to your next income date "
    "(overdue ones included; income due today or overdue does not count as the next income; "
    "if no income is scheduled in the next "
    f"{SAFE_TO_SPEND_WINDOW_DAYS} days, bills due in the next {SAFE_TO_SPEND_WINDOW_DAYS} days)."
)


def _f(value: Decimal) -> float:
    return float(value)


def calendar_out(projection: Projection, accounts: list[Account]) -> CalendarOut:
    by_id = {str(a.id): a for a in accounts}
    days = [
        CalendarDay(
            date=day.date,
            inflow=_f(day.inflow),
            outflow=_f(day.outflow),
            balance=_f(day.balance),
            is_low=day.is_low,
            accounts={
                account_id: CalendarAccountDay(
                    inflow=_f(a.inflow), outflow=_f(a.outflow), balance=_f(a.balance), is_low=a.is_low
                )
                for account_id, a in day.accounts.items()
            },
            events=[
                CalendarEvent(
                    id=e.flow_id, name=e.name, account_id=e.account_id, amount=_f(e.amount), kind=e.kind
                )
                for e in day.events
            ],
        )
        for day in projection.days
    ]

    account_rows: list[CalendarAccount] = []
    for pa in projection.accounts:
        lowest = min(projection.days, key=lambda d: (d.accounts[pa.id].balance, d.date))
        first_low = next((d.date for d in projection.days if d.accounts[pa.id].is_low), None)
        model = by_id[pa.id]
        account_rows.append(
            CalendarAccount(
                id=pa.id,
                name=pa.name,
                type=model.type.value,
                color=model.color,
                start_balance=_f(pa.balance),
                low_balance_threshold=None if pa.low_threshold is None else _f(pa.low_threshold),
                in_total=pa.in_total,
                min_balance=_f(lowest.accounts[pa.id].balance),
                min_balance_date=lowest.date,
                first_low_date=first_low,
            )
        )

    lowest_total = min(projection.days, key=lambda d: (d.balance, d.date))
    return CalendarOut(
        start=projection.start,
        end=projection.days[-1].date,
        start_balance=_f(sum((a.balance for a in projection.accounts if a.in_total), Decimal("0"))),
        min_balance=_f(lowest_total.balance),
        min_balance_date=lowest_total.date,
        accounts=account_rows,
        days=days,
    )


@router.get("/calendar", response_model=CalendarOut)
async def cash_flow_calendar(
    days: int = Query(60, ge=30, le=90, description="How many days to project, from today."),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Projected end-of-day balance per account and in total.

    Built from active recurring items at their expected amount, starting from
    each account's current balance. Overdue items are assumed to be paid today.
    """
    today = await get_app_date(db)
    projection, accounts = await build_calendar(db, today, days)
    return calendar_out(projection, accounts)


@router.put("/thresholds/{account_id}", response_model=ThresholdOut)
async def set_low_balance_threshold(
    account_id: uuid.UUID,
    data: ThresholdIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    account = (
        await db.execute(
            select(Account).where(Account.id == account_id, Account.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    account.low_balance_threshold = data.threshold
    await db.commit()
    return ThresholdOut(account_id=account.id, threshold=data.threshold)


@router.get("/safe-to-spend", response_model=SafeToSpendOut)
async def get_safe_to_spend(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    include_credit_cards: Annotated[
        bool,
        Query(description="Deduct current balances owed on active credit cards."),
    ] = False,
):
    today = await get_app_date(db)
    accounts = await load_accounts(db)
    result = safe_to_spend(
        liquid_accounts(accounts),
        await load_recurring_flows(db),
        await load_fund_allocations(db),
        today,
        credit_card_accounts=credit_card_accounts(accounts),
        include_credit_cards=include_credit_cards,
    )
    return SafeToSpendOut(
        as_of=today,
        amount=_f(result.amount),
        liquid_balance=_f(result.liquid_balance),
        fund_allocations=_f(result.fund_allocations),
        upcoming_bills=_f(result.upcoming_bills),
        credit_card_due=_f(result.credit_card_due),
        include_credit_cards=result.include_credit_cards,
        next_income_date=result.next_income_date,
        window_end=result.window_end,
        bills=[
            SafeToSpendBill(name=b.name, account_id=b.account_id, date=b.date, amount=_f(b.amount))
            for b in result.bills
        ],
        formula=(
            SAFE_TO_SPEND_FORMULA_WITH_CARDS
            if result.include_credit_cards
            else SAFE_TO_SPEND_FORMULA
        ),
    )
