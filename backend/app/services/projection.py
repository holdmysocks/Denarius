"""Day-by-day cash projection.

Pure functions with no database access: the cash-flow calendar, the
low-balance alert, "safe to spend" and what-if scenarios all feed the same
``Flow`` list through ``project_daily`` so they can never disagree.

Dates are plain calendar dates in the app timezone; callers pass ``start``
from ``get_app_date`` and nothing here looks at the clock.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from app.models.recurring_item import RecurringFrequency
from app.utils.date_utils import advance_by_frequency

ZERO = Decimal("0.00")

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
    # An unpaid occurrence dated before the projection start is still owed, so
    # it is carried onto the start date (once). Hypothetical flows turn it off.
    carry_overdue: bool = True
    # The item is posted by the daily auto-post job, which posts one period
    # per run: every missed period is owed, one per day from the start date.
    auto_post: bool = False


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


def scheduled_dates(flow: Flow) -> Iterator[date]:
    """The flow's due dates from ``first_date`` on, in order.

    Each date is the previous one advanced with ``advance_by_frequency`` — the
    same step that moves a recurring item's ``next_due_date`` when it is paid
    or auto-posted — so the projection lands on exactly the dates the item
    will really be due. A bill due Jan 31 is due Feb 28 and then Mar 28: once
    clamped to a shorter month it stays on that day, as the real item does.
    """
    d = flow.first_date
    yield d
    if flow.frequency is None:
        return
    try:
        frequency = RecurringFrequency(flow.frequency)
    except ValueError:
        raise ValueError(f"Unknown frequency: {flow.frequency}") from None
    for _ in range(_MAX_STEPS):
        d = advance_by_frequency(d, frequency)
        yield d


def occurrences(flow: Flow, start: date, end: date) -> list[date]:
    """Dates in ``[start, end]`` on which ``flow`` moves money.

    A flow whose first date is already past is overdue (when ``carry_overdue``):

    * ``auto_post`` flows follow the daily auto-post job, which posts one due
      period per run and advances the due date one step. Every missed period
      is therefore projected, one per day starting on ``start``, until the
      schedule has caught up.
    * other flows wait for the user: one catch-up payment is placed on
      ``start``, then the regular schedule resumes with the first date
      strictly after ``start``.
    """
    if end < start:
        return []

    def allowed(d: date) -> bool:
        return flow.end_date is None or d <= flow.end_date

    out: list[date] = []
    if flow.frequency is not None and flow.auto_post and flow.carry_overdue:
        previous = start - timedelta(days=1)
        for d in scheduled_dates(flow):
            if not allowed(d):
                break
            posted = max(d, previous + timedelta(days=1))
            if posted > end:
                break
            out.append(posted)
            previous = posted
        return out

    overdue = flow.first_date < start
    if overdue and flow.carry_overdue and allowed(flow.first_date):
        out.append(start)

    if flow.frequency is None:
        if start <= flow.first_date <= end and allowed(flow.first_date):
            out.append(flow.first_date)
        return out

    for d in scheduled_dates(flow):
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
