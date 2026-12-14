"""What-if scenarios: adjustments overlaid on the baseline projection.

Pure. A scenario is a list of adjustment dicts (validated by
``app.schemas.planning``); nothing here reads or writes the database, so a
scenario can never alter real data.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from dateutil.relativedelta import relativedelta

from app.models.account import AccountType
from app.services.networth_service import classify_account_balance
from app.services.projection import (
    Flow,
    Projection,
    ProjectionAccount,
    project_daily,
    scheduled_dates,
)

ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
_MAX_LOAN_MONTHS = 1200


def _q(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class ScenarioAccount:
    id: str
    name: str
    type: AccountType
    balance: Decimal
    liquid: bool


@dataclass(frozen=True)
class Loan:
    """An amortising debt, taken from its current balance forward."""

    account_id: str
    name: str
    balance: Decimal  # amount owed, positive
    annual_rate: Decimal  # percent, e.g. 6.5
    payment: Decimal  # regular monthly payment incl. any standing extra
    next_payment_date: date


@dataclass(frozen=True)
class ExtraPayment:
    amount: Decimal
    start_date: date
    monthly: bool
    # Cash account the extra is paid from; None leaves cash untouched.
    source_account_id: str | None = None


@dataclass(frozen=True)
class LoanRow:
    date: date
    interest: Decimal
    principal: Decimal
    balance: Decimal
    # Extra principal actually applied on this payment, per source account.
    extras: tuple[tuple[str | None, Decimal], ...] = ()


@dataclass(frozen=True)
class LoanSchedule:
    loan: Loan
    rows: list[LoanRow]
    payoff_date: date | None  # None: never paid off within the cap
    total_interest: Decimal

    def balance_on(self, d: date) -> Decimal:
        balance = self.loan.balance
        for row in self.rows:
            if row.date > d:
                break
            balance = row.balance
        return balance


def next_payment_date(start_date: date, today: date) -> date:
    """First monthly anniversary of ``start_date`` strictly after ``today``."""
    months = (today.year - start_date.year) * 12 + (today.month - start_date.month)
    k = max(1, months)
    d = start_date + relativedelta(months=k)
    while d <= today:
        k += 1
        d = start_date + relativedelta(months=k)
    return d


def amortize(loan: Loan, extras: list[ExtraPayment] | None = None) -> LoanSchedule:
    """Pay the loan down month by month. Extras go entirely to principal.

    A monthly extra applies to every payment dated on or after its start; a
    one-off extra is applied with the first payment on or after its date.
    An extra is never larger than what is still owed after the regular
    payment, so the final payment is not overpaid.
    """
    extras = extras or []
    monthly_rate = loan.annual_rate / Decimal("1200")
    balance = loan.balance
    rows: list[LoanRow] = []
    total_interest = ZERO
    payoff: date | None = None
    previous: date | None = None

    for k in range(_MAX_LOAN_MONTHS):
        if balance <= 0:
            break
        d = loan.next_payment_date + relativedelta(months=k)
        interest = _q(balance * monthly_rate)
        remaining = balance - min(max(loan.payment - interest, ZERO), balance)
        applied: list[tuple[str | None, Decimal]] = []
        for e in extras:
            due = (
                e.start_date <= d
                if e.monthly
                else e.start_date <= d and (previous is None or e.start_date > previous)
            )
            amount = min(e.amount, remaining) if due else ZERO
            if amount > 0:
                applied.append((e.source_account_id, amount))
                remaining -= amount
        principal = balance - remaining
        balance = _q(remaining)
        total_interest += interest
        rows.append(LoanRow(d, interest, principal, balance, tuple(applied)))
        previous = d
        if balance <= 0:
            payoff = d
    return LoanSchedule(loan, rows, payoff, _q(total_interest))


def split_flow(flow: Flow, at: date) -> tuple[Flow | None, Flow | None]:
    """Cut a flow into the part before ``at`` and the part from ``at`` on.

    The second part keeps the original schedule: it starts on one of the
    flow's own due dates and steps on from there exactly as the flow would,
    so only what happens on those dates can then be changed.
    """
    if at <= flow.first_date:
        return None, flow
    last_before = at - timedelta(days=1)
    before = replace(
        flow, end_date=min(flow.end_date, last_before) if flow.end_date else last_before
    )
    if flow.frequency is None:
        return before, None
    for d in scheduled_dates(flow):
        if flow.end_date and d > flow.end_date:
            return before, None
        if d >= at:
            return before, replace(flow, first_date=d, carry_overdue=False)
    return before, None


_ADJUSTED = ":adjusted"


def apply_adjustments(
    flows: list[Flow], adjustments: list[dict], today: date
) -> tuple[list[Flow], dict[str, list[ExtraPayment]]]:
    """Return the adjusted flow list and extra loan payments per loan account.

    Changes to an existing recurring item (``income_change``,
    ``remove_recurring``) are applied in date order, whatever their order in
    the list, and each one applies to everything the item still does from its
    date on. Several on one item therefore stack: a raise in March and
    another in September give the March amount until September; a raise
    followed by a later removal ends the raised flow on the removal date.
    Once removed, an item stays removed. Two changes on the same date: the
    later one in the list wins.
    """
    result = list(flows)
    loan_extras: dict[str, list[ExtraPayment]] = {}
    # Direction of each real item, taken before any change: a part whose
    # amount was changed to zero must not lose its sign.
    signs = {flow.id: Decimal(-1) if flow.amount < 0 else Decimal(1) for flow in flows}

    def replace_item(item_id: str, at: date, new_amount: Decimal | None) -> None:
        adjusted_id = f"{item_id}{_ADJUSTED}"
        updated: list[Flow] = []
        for flow in result:
            if flow.id not in (item_id, adjusted_id):
                updated.append(flow)
                continue
            before, after = split_flow(flow, at)
            if before is not None:
                updated.append(before)
            if after is not None and new_amount is not None:
                updated.append(
                    replace(after, id=adjusted_id, amount=signs.get(item_id, Decimal(1)) * new_amount)
                )
        result[:] = updated

    item_changes: list[tuple[date, int, str, Decimal | None]] = []
    for n, adj in enumerate(adjustments):
        kind = adj["type"]
        if kind == "income_change":
            item_changes.append(
                (adj["start_date"], n, str(adj["recurring_item_id"]), adj["new_amount"])
            )
        elif kind == "remove_recurring":
            item_changes.append(
                (adj.get("start_date") or today, n, str(adj["recurring_item_id"]), None)
            )
        elif kind in ("one_off", "add_recurring"):
            sign = Decimal(1) if adj["direction"] == "income" else Decimal(-1)
            result.append(
                Flow(
                    id=f"scenario:{n}",
                    name=adj["name"],
                    account_id=str(adj["account_id"]),
                    amount=sign * adj["amount"],
                    first_date=adj["date"] if kind == "one_off" else adj["start_date"],
                    frequency=None if kind == "one_off" else adj["frequency"],
                    end_date=None if kind == "one_off" else adj.get("end_date"),
                    kind="scenario",
                    carry_overdue=False,
                )
            )
        elif kind == "extra_loan_payment":
            monthly = adj["frequency"] == "monthly"
            source = adj.get("source_account_id")
            # The cash leg is added by project_scenario on the dates the loan
            # actually takes the extra, so it stops when the loan is paid off.
            loan_extras.setdefault(str(adj["loan_account_id"]), []).append(
                ExtraPayment(adj["amount"], adj["start_date"], monthly, str(source) if source else None)
            )
        else:
            raise ValueError(f"Unknown adjustment type: {kind}")

    for at, _, item_id, new_amount in sorted(item_changes, key=lambda c: (c[0], c[1])):
        replace_item(item_id, at, new_amount)
    return result, loan_extras


@dataclass(frozen=True)
class SeriesPoint:
    date: date
    liquid: Decimal
    net_worth: Decimal


@dataclass(frozen=True)
class LoanComparison:
    account_id: str
    name: str
    baseline_payoff_date: date | None
    scenario_payoff_date: date | None
    months_saved: int
    baseline_interest: Decimal
    scenario_interest: Decimal
    interest_saved: Decimal


@dataclass(frozen=True)
class ScenarioSide:
    points: list[SeriesPoint]
    min_liquid: Decimal
    min_liquid_date: date


@dataclass(frozen=True)
class ScenarioResult:
    start: date
    end: date
    baseline: ScenarioSide
    scenario: ScenarioSide
    loans: list[LoanComparison]

    @property
    def liquid_delta(self) -> Decimal:
        return self.scenario.points[-1].liquid - self.baseline.points[-1].liquid

    @property
    def net_worth_delta(self) -> Decimal:
        return self.scenario.points[-1].net_worth - self.baseline.points[-1].net_worth


def _side(
    accounts: list[ScenarioAccount],
    projection: Projection,
    schedules: dict[str, LoanSchedule],
    point_dates: list[date],
) -> ScenarioSide:
    by_date = {day.date: day for day in projection.days}
    points: list[SeriesPoint] = []
    for d in point_dates:
        day = by_date[d]
        net_worth = ZERO
        for account in accounts:
            if account.id in schedules:
                net_worth -= schedules[account.id].balance_on(d)
                continue
            is_asset, value = classify_account_balance(
                account.type, day.accounts[account.id].balance
            )
            net_worth += value if is_asset else -value
        points.append(SeriesPoint(d, day.balance, net_worth))
    lowest = min(projection.days, key=lambda day: (day.balance, day.date))
    return ScenarioSide(points, lowest.balance, lowest.date)


def baseline_forecast_flows(
    target_account_id: str,
    today: date,
    *,
    extra_expenses: Sequence[tuple[str, str, Decimal, str]] = (),
    budgets: Sequence[tuple[str, str, str, Decimal]] = (),
    expense_category_ids: set[str] | frozenset[str] = frozenset(),
    exclude_overlapping_budgets: bool = False,
) -> list[Flow]:
    """Turn Forecast Extra Expenses and Category Budgets into monthly/yearly flows.

    Synthetic flows start one period after ``today`` so Day 0 balances match real
    current accounts and 12 months contain 12 monthly / 1 yearly occurrence.
    """
    out: list[Flow] = []
    next_month = today + relativedelta(months=1)
    next_year = today + relativedelta(years=1)

    for eid, name, amount, frequency in extra_expenses:
        if amount <= 0:
            continue
        yearly = frequency == "yearly"
        out.append(
            Flow(
                id=f"baseline:extra:{eid}",
                name=name,
                account_id=target_account_id,
                amount=-abs(amount),
                first_date=next_year if yearly else next_month,
                frequency="annually" if yearly else "monthly",
                kind="extra",
                carry_overdue=False,
            )
        )

    for bid, category_id, name, amount in budgets:
        if amount <= 0:
            continue
        if exclude_overlapping_budgets and category_id in expense_category_ids:
            continue
        out.append(
            Flow(
                id=f"baseline:budget:{bid}",
                name=name,
                account_id=target_account_id,
                amount=-abs(amount),
                first_date=next_month,
                frequency="monthly",
                kind="budget",
                carry_overdue=False,
            )
        )
    return out


def project_scenario(
    accounts: list[ScenarioAccount],
    flows: list[Flow],
    loans: list[Loan],
    adjustments: list[dict],
    today: date,
    months: int,
) -> ScenarioResult:
    """Baseline vs. scenario over ``months`` months, sampled monthly.

    Loan balances follow their amortisation schedule; every other account
    moves only with its scheduled flows. Regular loan payments are assumed to
    already exist as recurring bills, so only *extra* payments are taken from
    cash here. An extra payment on a loan without mortgage details is ignored.
    """
    if months < 1:
        raise ValueError("months must be at least 1")
    end = today + relativedelta(months=months)
    days = (end - today).days + 1
    point_dates = [today + relativedelta(months=k) for k in range(months + 1)]

    adjusted_flows, loan_extras = apply_adjustments(flows, adjustments, today)

    base_schedules = {loan.account_id: amortize(loan) for loan in loans}
    scen_schedules = {
        loan.account_id: amortize(loan, loan_extras.get(loan.account_id)) for loan in loans
    }

    # Extra payments leave their cash account on the day the loan takes them.
    for schedule in scen_schedules.values():
        for row in schedule.rows:
            for n, (source, amount) in enumerate(row.extras):
                if source is None:
                    continue
                adjusted_flows.append(
                    Flow(
                        id=f"scenario:extra:{schedule.loan.account_id}:{row.date.isoformat()}:{n}",
                        name=f"Extra payment · {schedule.loan.name}",
                        account_id=source,
                        amount=-amount,
                        first_date=row.date,
                        kind="scenario",
                        carry_overdue=False,
                    )
                )

    loan_ids = set(base_schedules)
    cash = [
        ProjectionAccount(a.id, a.name, a.balance, None, in_total=a.liquid)
        for a in accounts
        if a.id not in loan_ids
    ]
    baseline = _side(accounts, project_daily(cash, flows, today, days), base_schedules, point_dates)
    scenario = _side(
        accounts, project_daily(cash, adjusted_flows, today, days), scen_schedules, point_dates
    )

    comparisons: list[LoanComparison] = []
    for loan in loans:
        base, scen = base_schedules[loan.account_id], scen_schedules[loan.account_id]
        months_saved = (
            len(base.rows) - len(scen.rows) if base.payoff_date and scen.payoff_date else 0
        )
        comparisons.append(
            LoanComparison(
                loan.account_id,
                loan.name,
                base.payoff_date,
                scen.payoff_date,
                months_saved,
                base.total_interest,
                scen.total_interest,
                base.total_interest - scen.total_interest,
            )
        )
    return ScenarioResult(today, end, baseline, scenario, comparisons)
