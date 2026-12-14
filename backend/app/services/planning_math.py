"""Sinking-fund and safe-to-spend arithmetic. Pure — no database, no clock."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal

from app.services.projection import Flow, ProjectionAccount, occurrences

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")

SAFE_TO_SPEND_WINDOW_DAYS = 30


def contributions_left(today: date, target_date: date) -> int:
    """Monthly contributions still available before ``target_date``.

    One contribution per calendar month, starting with the current month and
    ending with the month before the target month. A target in the current
    month, or already past, leaves a single contribution: everything, now.
    """
    months = (target_date.year - today.year) * 12 + (target_date.month - today.month)
    return max(1, months)


def required_monthly_contribution(
    target_amount: Decimal,
    allocated: Decimal,
    today: date,
    target_date: date | None,
) -> Decimal | None:
    """Amount to set aside each month to reach the target on time.

    ``None`` when the fund has no target date. Rounded *up* to the cent so the
    contributions never fall a cent short.
    """
    if target_date is None:
        return None
    remaining = target_amount - allocated
    if remaining <= 0:
        return ZERO
    per_month = remaining / contributions_left(today, target_date)
    return per_month.quantize(_CENT, rounding=ROUND_UP)


def expected_allocation(
    target_amount: Decimal, start_date: date, target_date: date, today: date
) -> Decimal:
    """Where a fund saved in a straight line from start to target should be today."""
    total_days = (target_date - start_date).days
    if total_days <= 0 or today >= target_date:
        return target_amount
    elapsed = max(0, (today - start_date).days)
    return (target_amount * elapsed / total_days).quantize(_CENT, rounding=ROUND_HALF_UP)


def fund_status(
    target_amount: Decimal,
    allocated: Decimal,
    start_date: date,
    target_date: date | None,
    today: date,
) -> str:
    """``complete`` | ``no_deadline`` | ``overdue`` | ``on_track`` | ``behind``."""
    if allocated >= target_amount:
        return "complete"
    if target_date is None:
        return "no_deadline"
    if target_date < today:
        return "overdue"
    expected = expected_allocation(target_amount, start_date, target_date, today)
    return "on_track" if allocated >= expected else "behind"


@dataclass(frozen=True)
class UpcomingBill:
    flow_id: str
    name: str
    account_id: str
    date: date
    amount: Decimal


@dataclass(frozen=True)
class SafeToSpend:
    amount: Decimal
    liquid_balance: Decimal
    fund_allocations: Decimal
    upcoming_bills: Decimal
    credit_card_due: Decimal
    include_credit_cards: bool
    next_income_date: date | None
    window_end: date
    bills: list[UpcomingBill]


def safe_to_spend(
    liquid_accounts: list[ProjectionAccount],
    flows: list[Flow],
    fund_allocations: list[tuple[str, Decimal]],
    today: date,
    window_days: int = SAFE_TO_SPEND_WINDOW_DAYS,
    credit_card_accounts: Sequence[ProjectionAccount] = (),
    include_credit_cards: bool = False,
) -> SafeToSpend:
    """safe to spend = liquid balances − fund allocations − bills before next income [− credit cards due].

    * liquid balances: current balance of every account in ``liquid_accounts``
      (the caller passes active checking, savings and cash accounts).
    * fund allocations: money earmarked in sinking funds that live in one of
      those accounts (``(account_id, allocated)`` pairs; others are ignored).
      Per account the deduction is capped at that account's balance (zero for
      an overdrawn account): a fund allocated beyond the money in its own
      account cannot claim money held in another account.
    * credit cards due: when ``include_credit_cards`` is true, the total
      owed across ``credit_card_accounts`` (``max(-balance, 0)`` per card, so
      overpaid/positive card balances do not inflate liquid cash) is also
      deducted. ``credit_card_due`` is always computed and returned.
    * bills before next income: every bill/subscription occurrence on those
      accounts dated from today up to and including the next income date.
      Overdue items count as due today (auto-posted items once per missed
      period, as they will be posted). The next income date is the earliest
      income occurrence *after* today: income due today or overdue has not
      arrived yet and cannot end the window, so the window runs to the
      occurrence that follows it. With none inside ``window_days`` the window
      is simply the next ``window_days`` days and the date is ``None``.

    The result may be negative: more is committed than is on hand.
    """
    liquid_ids = {a.id for a in liquid_accounts}
    horizon = today + timedelta(days=window_days)
    relevant = [f for f in flows if f.account_id in liquid_ids]

    next_income: date | None = None
    for flow in relevant:
        if flow.amount <= 0:
            continue
        upcoming_income = [d for d in occurrences(flow, today, horizon) if d > today]
        if upcoming_income and (next_income is None or upcoming_income[0] < next_income):
            next_income = upcoming_income[0]
    window_end = next_income or horizon

    bills: list[UpcomingBill] = []
    for flow in relevant:
        if flow.amount >= 0:
            continue
        for d in occurrences(flow, today, window_end):
            bills.append(UpcomingBill(flow.id, flow.name, flow.account_id, d, -flow.amount))
    bills.sort(key=lambda b: (b.date, b.name))

    liquid = sum((a.balance for a in liquid_accounts), ZERO)
    allocated: dict[str, Decimal] = {}
    for account_id, amount in fund_allocations:
        if account_id in liquid_ids:
            allocated[account_id] = allocated.get(account_id, ZERO) + amount
    earmarked = sum(
        (min(allocated.get(a.id, ZERO), max(a.balance, ZERO)) for a in liquid_accounts), ZERO
    )
    upcoming = sum((b.amount for b in bills), ZERO)
    card_due = sum((max(-a.balance, ZERO) for a in credit_card_accounts), ZERO)
    deducted_cards = card_due if include_credit_cards else ZERO
    return SafeToSpend(
        amount=liquid - earmarked - upcoming - deducted_cards,
        liquid_balance=liquid,
        fund_allocations=earmarked,
        upcoming_bills=upcoming,
        credit_card_due=card_due,
        include_credit_cards=include_credit_cards,
        next_income_date=next_income,
        window_end=window_end,
        bills=bills,
    )
