"""Pure detection logic for price drift and unregistered subscriptions.

Nothing here touches the database or the clock: callers pass plain rows and
``today``, so every function is deterministic and unit-testable. The database
side lives in ``subscription_service``.
"""

import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from statistics import median

from app.models.recurring_item import RecurringFrequency
from app.utils.date_utils import advance_by_frequency

CENT = Decimal("0.01")

OCCURRENCES_PER_YEAR: dict[RecurringFrequency, int] = {
    RecurringFrequency.weekly: 52,
    RecurringFrequency.biweekly: 26,
    RecurringFrequency.monthly: 12,
    RecurringFrequency.quarterly: 4,
    RecurringFrequency.semiannually: 2,
    RecurringFrequency.annually: 1,
}


@dataclass(frozen=True)
class Cadence:
    frequency: RecurringFrequency
    min_days: int  # shortest gap between payments that still counts
    max_days: int  # longest gap (jitter, weekends, short/long months)
    min_occurrences: int


# Windows do not overlap, so a gap belongs to at most one cadence.
CADENCES: tuple[Cadence, ...] = (
    Cadence(RecurringFrequency.weekly, 5, 9, 4),
    Cadence(RecurringFrequency.biweekly, 11, 17, 4),
    Cadence(RecurringFrequency.monthly, 26, 35, 3),
    Cadence(RecurringFrequency.quarterly, 84, 98, 3),
    Cadence(RecurringFrequency.semiannually, 172, 192, 3),
    Cadence(RecurringFrequency.annually, 351, 379, 2),
)

# Share of gaps that must fit the cadence (one skipped/late payment in five is fine).
REGULARITY = 0.8
# Payments within this fraction of the series' smallest amount are "the same price".
AMOUNT_TOLERANCE = Decimal("0.15")
# A series whose next payment is this many cadence-lengths late has stopped.
STALE_FACTOR = 1.5
# Only the most recent payments decide the cadence.
MAX_OCCURRENCES = 12
# Fixed-amount items: ignore differences below this fraction (rounding, FX noise).
DRIFT_TOLERANCE = Decimal("0.01")


@dataclass(frozen=True)
class TxnRow:
    """The parts of a transaction the detectors need."""

    date: date
    amount: Decimal
    description: str | None = None
    type: str = "expense"
    id: uuid.UUID | None = None
    recurring_item_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None
    expense_account_id: uuid.UUID | None = None
    deleted_at: datetime | None = None
    is_hidden: bool = False
    is_transfer: bool = False


@dataclass(frozen=True)
class PriceDrift:
    old_amount: Decimal
    new_amount: Decimal
    change: Decimal
    percent_change: Decimal  # e.g. 12.5 for +12.5%
    annual_impact: Decimal
    direction: str  # "increase" | "decrease"
    since_date: date  # first payment at the new amount
    occurrences: int  # consecutive latest payments at the new amount
    previous_amount: Decimal | None  # the payment before the change, if any


@dataclass(frozen=True)
class SubscriptionCandidate:
    key: str
    name: str
    frequency: RecurringFrequency
    typical_amount: Decimal
    last_amount: Decimal
    last_date: date
    next_expected_date: date
    occurrences: int
    monthly_cost: Decimal
    yearly_cost: Decimal
    category_id: uuid.UUID | None = None
    account_id: uuid.UUID | None = None
    expense_account_id: uuid.UUID | None = None
    transaction_ids: tuple[uuid.UUID, ...] = field(default_factory=tuple)


def _q(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def yearly_cost(amount: Decimal, frequency: RecurringFrequency) -> Decimal:
    return _q(abs(amount) * OCCURRENCES_PER_YEAR[frequency])


def monthly_cost(amount: Decimal, frequency: RecurringFrequency) -> Decimal:
    return _q(abs(amount) * OCCURRENCES_PER_YEAR[frequency] / 12)


def normalize_payee(description: str | None) -> str:
    """Reduce a description to a stable payee key.

    Lower-cases, drops punctuation and any token containing a digit (reference
    numbers, dates, store ids), so "NETFLIX.COM *4821" and "Netflix.com 9930"
    are the same payee.
    """
    tokens = re.split(r"[^a-z0-9]+", (description or "").lower())
    words = [t for t in tokens if t and not any(c.isdigit() for c in t)]
    return " ".join(words or [t for t in tokens if t])


def _live(rows: list[TxnRow]) -> list[TxnRow]:
    return [r for r in rows if r.deleted_at is None and not r.is_hidden]


# ── Price drift ────────────────────────────────────────────────────────────────

def _same_price(a: Decimal, b: Decimal) -> bool:
    return abs(a - b) <= max(CENT, _q(max(a, b) * DRIFT_TOLERANCE))


def detect_price_drift(
    amount: Decimal,
    frequency: RecurringFrequency,
    payments: list[TxnRow],
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
) -> PriceDrift | None:
    """Compare an item's configured amount with what was actually paid.

    Drift is reported when the most recent payment differs from the configured
    amount. A payment inside a configured ``amount_min``–``amount_max`` range is
    expected variation (a utility bill), not drift. A one-off odd payment
    followed by a normal one is not drift either, because only the latest
    payment counts.
    """
    history = sorted(_live(payments), key=lambda r: (r.date, str(r.id)))
    if not history:
        return None
    old = abs(amount)
    new = abs(history[-1].amount)
    if old <= 0 or _same_price(old, new):
        return None
    if amount_min is not None and amount_max is not None and amount_min <= new <= amount_max:
        return None

    run = 0
    for row in reversed(history):
        if not _same_price(abs(row.amount), new):
            break
        run += 1
    previous = abs(history[-run - 1].amount) if run < len(history) else None
    change = _q(new - old)
    return PriceDrift(
        old_amount=_q(old),
        new_amount=_q(new),
        change=change,
        percent_change=(change / old * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP),
        annual_impact=_q(change * OCCURRENCES_PER_YEAR[frequency]),
        direction="increase" if change > 0 else "decrease",
        since_date=history[-run].date,
        occurrences=run,
        previous_amount=_q(previous) if previous is not None else None,
    )


def drift_key(item_id: uuid.UUID, new_amount: Decimal) -> str:
    """Names one price-change event: dismissing or alerting on it is per new amount."""
    return f"{item_id}:{_q(new_amount)}"


# ── Unregistered subscriptions ─────────────────────────────────────────────────

def detect_cadence(dates: list[date]) -> Cadence | None:
    """The cadence a list of payment dates follows, or None if it is irregular."""
    ordered = sorted(dates)[-MAX_OCCURRENCES:]
    gaps = [(b - a).days for a, b in zip(ordered, ordered[1:])]
    if not gaps:
        return None
    typical = median(gaps)
    for cadence in CADENCES:
        if not cadence.min_days <= typical <= cadence.max_days:
            continue
        if len(ordered) < cadence.min_occurrences:
            return None
        fitting = sum(1 for g in gaps if cadence.min_days <= g <= cadence.max_days)
        # Integer form of fitting / len(gaps) >= REGULARITY, to stay exact.
        return cadence if fitting * 10 >= len(gaps) * int(REGULARITY * 10) else None
    return None


def _amount_clusters(rows: list[TxnRow]) -> list[list[TxnRow]]:
    """Group payments whose amounts are within AMOUNT_TOLERANCE of the smallest in the group."""
    clusters: list[list[TxnRow]] = []
    for row in sorted(rows, key=lambda r: (abs(r.amount), r.date, str(r.id))):
        if clusters and abs(row.amount) <= abs(clusters[-1][0].amount) * (1 + AMOUNT_TOLERANCE):
            clusters[-1].append(row)
        else:
            clusters.append([row])
    return clusters


def _matches_known(payee: str, known_names: list[str]) -> bool:
    words = set(payee.split())
    for name in known_names:
        known = set(normalize_payee(name).split())
        if known and (known <= words or words <= known):
            return True
    return False


def detect_subscriptions(
    transactions: list[TxnRow],
    today: date,
    known_names: list[str] | None = None,
    ignored_keys: set[str] | None = None,
) -> list[SubscriptionCandidate]:
    """Find expenses that repeat like a subscription but have no recurring item.

    Payments are grouped by payee, then by similar amount; a group is a
    candidate when its dates follow a cadence and it is still running. A payee
    where most payments do not fit any pattern (a supermarket, a fuel station)
    is rejected outright, even if a few visits happen to line up.

    ``known_names`` are names of existing recurring items; ``ignored_keys`` are
    candidates the user chose to ignore. Sorted by yearly cost, highest first.
    """
    known_names = known_names or []
    ignored_keys = ignored_keys or set()

    by_payee: dict[str, list[TxnRow]] = {}
    for row in _live(transactions):
        if row.type != "expense" or row.is_transfer or row.recurring_item_id is not None:
            continue
        if abs(row.amount) <= 0:
            continue
        payee = normalize_payee(row.description)
        if payee:
            by_payee.setdefault(payee, []).append(row)

    candidates: list[SubscriptionCandidate] = []
    for payee in sorted(by_payee):
        if _matches_known(payee, known_names):
            continue
        rows = by_payee[payee]
        found: list[tuple[Cadence, list[TxnRow]]] = []
        for cluster in _amount_clusters(rows):
            cluster.sort(key=lambda r: (r.date, str(r.id)))
            cadence = detect_cadence([r.date for r in cluster])
            if cadence is not None:
                found.append((cadence, cluster))
        regular = sum(len(cluster) for _, cluster in found)
        if regular < len(rows) - regular:
            continue  # mostly irregular spending at this payee

        for cadence, cluster in found:
            cluster = cluster[-MAX_OCCURRENCES:]
            last = cluster[-1]
            if (today - last.date).days > cadence.max_days * STALE_FACTOR:
                continue  # stopped: cancelled or a finished instalment plan
            key = f"{payee}|{cadence.frequency.value}"
            if key in ignored_keys:
                continue
            amounts = sorted(abs(r.amount) for r in cluster)
            typical = _q(amounts[(len(amounts) - 1) // 2])  # lower median: a real price
            last_amount = _q(abs(last.amount))
            categories = Counter(r.category_id for r in cluster if r.category_id is not None)
            candidates.append(SubscriptionCandidate(
                key=key,
                name=(last.description or payee).strip(),
                frequency=cadence.frequency,
                typical_amount=typical,
                last_amount=last_amount,
                last_date=last.date,
                next_expected_date=advance_by_frequency(last.date, cadence.frequency),
                occurrences=len(cluster),
                monthly_cost=monthly_cost(last_amount, cadence.frequency),
                yearly_cost=yearly_cost(last_amount, cadence.frequency),
                # Ties go to the most recent payment's category.
                category_id=max(
                    categories, key=lambda c: (categories[c], c == last.category_id, str(c)), default=None
                ),
                account_id=last.account_id,
                expense_account_id=last.expense_account_id,
                transaction_ids=tuple(r.id for r in cluster if r.id is not None),
            ))

    # Two series of one payee at the same cadence share a key; keep the costlier.
    best: dict[str, SubscriptionCandidate] = {}
    for c in candidates:
        if c.key not in best or c.yearly_cost > best[c.key].yearly_cost:
            best[c.key] = c
    return sorted(best.values(), key=lambda c: (-c.yearly_cost, c.key))


def lookback_start(today: date) -> date:
    """How far back history is needed: enough for three yearly payments."""
    return today - timedelta(days=800)
