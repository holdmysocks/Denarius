"""Database side of subscription and price-drift detection.

Loads rows, hands them to the pure functions in ``subscription_detection`` and
applies the user's decisions (accept, dismiss, ignore, restore).
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.category import Category, CategoryType
from app.models.recurring_item import RecurringItem, RecurringType
from app.models.subscription_dismissal import KIND_DRIFT, KIND_SUGGESTION, SubscriptionDismissal
from app.models.transaction import Transaction, TransactionType
from app.services.push_service import PushMessage
from app.services.recurring_service import _keywords_match
from app.services.subscription_detection import (
    PriceDrift,
    SubscriptionCandidate,
    TxnRow,
    detect_price_drift,
    detect_subscriptions,
    drift_key,
    lookback_start,
    monthly_cost,
    yearly_cost,
)


@dataclass(frozen=True)
class ItemCost:
    item: RecurringItem
    monthly_cost: Decimal
    yearly_cost: Decimal
    drift: PriceDrift | None


@dataclass(frozen=True)
class Suggestion:
    candidate: SubscriptionCandidate
    category_id: uuid.UUID | None
    category_conflict: bool


def to_row(txn: Transaction) -> TxnRow:
    return TxnRow(
        date=txn.date,
        amount=txn.amount,
        description=txn.description,
        type=txn.type.value,
        id=txn.id,
        recurring_item_id=txn.recurring_item_id,
        category_id=txn.category_id,
        account_id=txn.account_id,
        expense_account_id=txn.expense_account_id,
        deleted_at=txn.deleted_at,
        is_hidden=txn.is_hidden,
        is_transfer=(
            txn.type == TransactionType.transfer
            or txn.transfer_account_id is not None
            or txn.paired_transaction_id is not None
        ),
    )


async def _dismissed_keys(db: AsyncSession, kind: str) -> set[str]:
    return set(
        (
            await db.execute(
                select(SubscriptionDismissal.key).where(
                    SubscriptionDismissal.kind == kind,
                    SubscriptionDismissal.deleted_at.is_(None),
                )
            )
        ).scalars()
    )


def _item_drift(item: RecurringItem, payments: list[TxnRow], dismissed: set[str]) -> PriceDrift | None:
    drift = detect_price_drift(item.amount, item.frequency, payments, item.amount_min, item.amount_max)
    if drift is None or drift_key(item.id, drift.new_amount) in dismissed:
        return None
    return drift


async def recurring_outflows(db: AsyncSession, today: date) -> list[ItemCost]:
    """Active bills and subscriptions with their cost and any open price drift, costliest first."""
    items = (
        await db.execute(
            select(RecurringItem).where(
                RecurringItem.is_active.is_(True),
                RecurringItem.deleted_at.is_(None),
                RecurringItem.type != RecurringType.income,
            )
        )
    ).scalars().all()
    if not items:
        return []

    payments: dict[uuid.UUID, list[TxnRow]] = {}
    txns = (
        await db.execute(
            select(Transaction).where(
                Transaction.recurring_item_id.in_([i.id for i in items]),
                Transaction.deleted_at.is_(None),
                Transaction.is_hidden.is_(False),
                Transaction.type == TransactionType.expense,
                Transaction.date >= lookback_start(today),
            )
        )
    ).scalars().all()
    for txn in txns:
        payments.setdefault(txn.recurring_item_id, []).append(to_row(txn))

    dismissed = await _dismissed_keys(db, KIND_DRIFT)
    costs = [
        ItemCost(
            item=item,
            monthly_cost=monthly_cost(item.amount, item.frequency),
            yearly_cost=yearly_cost(item.amount, item.frequency),
            drift=_item_drift(item, payments.get(item.id, []), dismissed),
        )
        for item in items
    ]
    return sorted(costs, key=lambda c: (-c.yearly_cost, c.item.name.lower(), str(c.item.id)))


async def get_item_drift(db: AsyncSession, item: RecurringItem, today: date) -> PriceDrift | None:
    for cost in await recurring_outflows(db, today):
        if cost.item.id == item.id:
            return cost.drift
    return None


async def suggestions(db: AsyncSession, today: date) -> list[Suggestion]:
    """Repeating expenses that are not linked to any recurring item and not ignored."""
    txns = (
        await db.execute(
            select(Transaction).where(
                Transaction.deleted_at.is_(None),
                Transaction.is_hidden.is_(False),
                Transaction.type == TransactionType.expense,
                Transaction.recurring_item_id.is_(None),
                Transaction.date >= lookback_start(today),
                Transaction.date <= today,
            )
        )
    ).scalars().all()
    items = (
        await db.execute(select(RecurringItem).where(RecurringItem.deleted_at.is_(None)))
    ).scalars().all()

    candidates = detect_subscriptions(
        [to_row(t) for t in txns],
        today,
        known_names=[i.name for i in items],
        ignored_keys=await _dismissed_keys(db, KIND_SUGGESTION),
    )
    keywords = [i.keyword_match for i in items if i.keyword_match]
    candidates = [c for c in candidates if not any(_keywords_match(c.name, k) for k in keywords)]

    category_ids = {c.category_id for c in candidates if c.category_id}
    categories = {
        cat.id: cat
        for cat in (
            await db.execute(select(Category).where(Category.id.in_(category_ids)))
        ).scalars()
    } if category_ids else {}
    taken = {i.category_id for i in items if i.is_active and i.category_id}

    out: list[Suggestion] = []
    for c in candidates:
        cat = categories.get(c.category_id)
        usable = cat is not None and cat.type == CategoryType.expense and getattr(cat, "deleted_at", None) is None
        conflict = bool(usable and cat.once_per_month and cat.id in taken)
        out.append(Suggestion(c, cat.id if usable and not conflict else None, conflict))
    return out


async def link_history(db: AsyncSession, item: RecurringItem, candidate: SubscriptionCandidate) -> None:
    """Attach a suggestion's past payments to the recurring item created from it."""
    await db.execute(
        update(Transaction)
        .where(
            Transaction.id.in_(candidate.transaction_ids),
            Transaction.recurring_item_id.is_(None),
            Transaction.deleted_at.is_(None),
        )
        .values(recurring_item_id=item.id)
    )
    item.last_paid_date = candidate.last_date
    item.last_paid_amount = candidate.last_amount
    if candidate.transaction_ids:
        item.last_paid_transaction_id = candidate.transaction_ids[-1]


async def dismiss(
    db: AsyncSession,
    kind: str,
    key: str,
    user_id: uuid.UUID,
    label: str | None = None,
    recurring_item_id: uuid.UUID | None = None,
) -> None:
    await db.execute(
        pg_insert(SubscriptionDismissal)
        .values(
            kind=kind,
            key=key,
            label=label[:255] if label else None,
            recurring_item_id=recurring_item_id,
            created_by=user_id,
        )
        .on_conflict_do_nothing(index_elements=["kind", "key"], index_where=text("deleted_at IS NULL"))
    )
    await db.commit()


async def list_dismissals(db: AsyncSession) -> list[SubscriptionDismissal]:
    return list(
        (
            await db.execute(
                select(SubscriptionDismissal)
                .where(SubscriptionDismissal.deleted_at.is_(None))
                .order_by(SubscriptionDismissal.created_at.desc(), SubscriptionDismissal.id)
            )
        ).scalars()
    )


async def restore(db: AsyncSession, dismissal_id: uuid.UUID) -> bool:
    row = await db.get(SubscriptionDismissal, dismissal_id)
    if row is None or row.deleted_at is not None:
        return False
    row.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    return True


def accept_drift(item: RecurringItem, drift: PriceDrift) -> None:
    """Make the new price the item's configured amount, keeping any range valid."""
    item.amount = drift.new_amount
    if item.amount_min is not None and item.amount_min > drift.new_amount:
        item.amount_min = drift.new_amount
    if item.amount_max is not None and item.amount_max < drift.new_amount:
        item.amount_max = drift.new_amount


async def price_increase_alerts(db: AsyncSession, today: date) -> list[tuple[str, PushMessage]]:
    """(dedupe key, message) for every open price increase; one key per item and new price."""
    alerts = []
    for cost in await recurring_outflows(db, today):
        drift = cost.drift
        if drift is None or drift.direction != "increase":
            continue
        alerts.append((
            f"price:{drift_key(cost.item.id, drift.new_amount)}",
            PushMessage(
                title=f"{cost.item.name} went up {drift.percent_change}%",
                body=(
                    f"${drift.old_amount:,.2f} → ${drift.new_amount:,.2f}"
                    f" · ${drift.annual_impact:,.2f} more per year"
                ),
                url="/recurring?tab=insights",
                tag=f"price-{cost.item.id}",
            ),
        ))
    return alerts
