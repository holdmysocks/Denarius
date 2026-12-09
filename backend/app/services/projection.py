"""Day-by-day cash projection.

Pure functions with no database access: the cash-flow calendar, the
low-balance alert, "safe to spend" and what-if scenarios all feed the same
``Flow`` list through ``project_daily`` so they can never disagree.

Dates are plain calendar dates in the app timezone; callers pass ``start``
from ``get_app_date`` and nothing here looks at the clock.
"""

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta

ZERO = Decimal("0.00")

# frequency -> (unit, count). Month-based steps are applied from the anchor
# date (anchor + k * step), so a bill anchored on the 31st lands on Feb 28/29
# and returns to the 31st in March instead of drifting to the 28th.
_STEPS: dict[str, tuple[str, int]] = {
    "weekly": ("weeks", 1),
    "biweekly": ("weeks", 2),
    "monthly": ("months", 1),
    "quarterly": ("months", 3),
    "semiannually": ("months", 6),
    "annually": ("months", 12),
}

# Guard against a pathological anchor decades in the past.
_MAX_STEPS = 20_000


@dataclass(frozen=True)
class ProjectionAccount:
    id: str
    name: str
    balance: Decimal
    low_threshold: Decimal | None = None
    # Whether the account counts towards the projected total (liquid money).
    in_total: bool = True


@dataclass(frozen=True)
class Flow:
    """A scheduled movement of money on one account.

    ``amount`` is signed: positive is money in, negative is money out.
    ``frequency`` is a ``RecurringFrequency`` value, or ``None`` for a one-off.
    """

    id: str
    name: str
    account_id: str
    amount: Decimal
    first_date: date
    frequency: str | None = None
    kind: str = "bill"
    # Last date (inclusive) on which the flow can occur.
    end_date: date | None = None
    # Preferred day for month-based frequencies, clamped to the month's length.
    day_of_month: int | None = None
    # An unpaid occurrence dated before the projection start is still owed, so
    # it is carried onto the start date (once). Hypothetical flows turn it off.
    carry_overdue: bool = True


@dataclass(frozen=True)
class DayEvent:
    flow_id: str
    name: str
    account_id: str
    amount: Decimal
    kind: str


@dataclass
class AccountDay:
    inflow: Decimal = ZERO
    outflow: Decimal = ZERO
    balance: Decimal = ZERO
    is_low: bool = False


@dataclass
class ProjectedDay:
    date: date
    inflow: Decimal = ZERO
    outflow: Decimal = ZERO
    balance: Decimal = ZERO
    is_low: bool = False
    accounts: dict[str, AccountDay] = field(default_factory=dict)
    events: list[DayEvent] = field(default_factory=list)


@dataclass
class Projection:
    start: date
    accounts: list[ProjectionAccount]
    days: list[ProjectedDay]


def _scheduled(flow: Flow, k: int) -> date:
    """The k-th scheduled date of a recurring flow (k = 0 is ``first_date``)."""
    unit, count = _STEPS[flow.frequency]  # type: ignore[index]
    if unit == "weeks":
        return flow.first_date + timedelta(weeks=count * k)
    d = flow.first_date + relativedelta(months=count * k)
    if k and flow.day_of_month:
        last = calendar.monthrange(d.year, d.month)[1]
        d = d.replace(day=min(flow.day_of_month, last))
    return d


def occurrences(flow: Flow, start: date, end: date) -> list[date]:
    """Dates in ``[start, end]`` on which ``flow`` moves money.

    A flow whose first date is already past is overdue: one catch-up payment
    is placed on ``start`` (when ``carry_overdue``), then the regular schedule
    resumes with the first date strictly after ``start``.
    """
    if end < start:
        return []
    if flow.frequency is not None and flow.frequency not in _STEPS:
        raise ValueError(f"Unknown frequency: {flow.frequency}")

    def allowed(d: date) -> bool:
        return flow.end_date is None or d <= flow.end_date

    out: list[date] = []
    overdue = flow.first_date < start
    if overdue and flow.carry_overdue and allowed(flow.first_date):
        out.append(start)

    if flow.frequency is None:
        if start <= flow.first_date <= end and allowed(flow.first_date):
            out.append(flow.first_date)
        return out

    for k in range(_MAX_STEPS):
        d = _scheduled(flow, k)
        if d > end or not allowed(d):
            break
        # After a catch-up payment the schedule resumes strictly after start.
        if d > start or (d == start and not out):
            out.append(d)
    return out


def project_daily(
    accounts: list[ProjectionAccount],
    flows: list[Flow],
    start: date,
    days: int,
) -> Projection:
    """End-of-day balances for ``days`` days starting on ``start`` (inclusive)."""
    if days < 1:
        raise ValueError("days must be at least 1")
    end = start + timedelta(days=days - 1)
    known = {a.id for a in accounts}

    by_date: dict[date, list[DayEvent]] = {}
    for flow in flows:
        if flow.account_id not in known or flow.amount == 0:
            continue
        for d in occurrences(flow, start, end):
            by_date.setdefault(d, []).append(
                DayEvent(flow.id, flow.name, flow.account_id, flow.amount, flow.kind)
            )

    balances = {a.id: a.balance for a in accounts}
    result: list[ProjectedDay] = []
    for offset in range(days):
        current = start + timedelta(days=offset)
        day = ProjectedDay(date=current, accounts={a.id: AccountDay() for a in accounts})
        for event in sorted(by_date.get(current, []), key=lambda e: (e.amount < 0, e.name)):
            acct = day.accounts[event.account_id]
            if event.amount > 0:
                acct.inflow += event.amount
            else:
                acct.outflow += -event.amount
            balances[event.account_id] += event.amount
            day.events.append(event)
        for a in accounts:
            acct = day.accounts[a.id]
            acct.balance = balances[a.id]
            acct.is_low = a.low_threshold is not None and acct.balance < a.low_threshold
            if a.in_total:
                day.inflow += acct.inflow
                day.outflow += acct.outflow
                day.balance += acct.balance
            day.is_low = day.is_low or acct.is_low
        result.append(day)
    return Projection(start=start, accounts=list(accounts), days=result)


@dataclass(frozen=True)
class LowBalanceCrossing:
    account_id: str
    account_name: str
    date: date
    balance: Decimal
    threshold: Decimal


def first_low_crossings(projection: Projection) -> list[LowBalanceCrossing]:
    """For each account with a threshold, the first day its balance crosses
    from at-or-above the threshold to below it.

    An account that is already below its threshold before the first day has
    not *crossed* — that occurrence started in the past — so it is reported
    only if it recovers and drops again.
    """
    crossings: list[LowBalanceCrossing] = []
    for account in projection.accounts:
        if account.low_threshold is None:
            continue
        previous = account.balance
        for day in projection.days:
            balance = day.accounts[account.id].balance
            if previous >= account.low_threshold > balance:
                crossings.append(
                    LowBalanceCrossing(
                        account.id, account.name, day.date, balance, account.low_threshold
                    )
                )
                break
            previous = balance
    return crossings
