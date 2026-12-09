"""The one definition of "money spent" for a date range.

The Dashboard's Monthly Spending card and the Budgets tab both report how much
was spent this month. They used to build their own queries, drifted apart and
showed different totals, so every spending total now comes from here.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models.account import Account, AccountType
from app.models.transaction import Transaction, TransactionSplit, TransactionType

# Payments recorded on a mortgage or loan account are principal movements, not
# spending; the matching payment from checking is what counts.
LIABILITY_ACCOUNT_TYPES = (AccountType.mortgage, AccountType.loan)


# Category attribution. A split transaction contributes one row per split,
# each with its own category and amount; an unsplit one contributes a single
# row with its own. Queries that group or filter by category must join
# through ``with_allocations`` and use these two expressions instead of
# ``Transaction.category_id`` / ``Transaction.amount``. Totals are unchanged
# by the join because splits always sum to the transaction amount.
ALLOCATED_CATEGORY_ID = func.coalesce(TransactionSplit.category_id, Transaction.category_id)
ALLOCATED_AMOUNT = func.coalesce(TransactionSplit.amount, Transaction.amount)


def with_allocations(query):
    """Left-join a transaction query to its splits (see ALLOCATED_*)."""
    return query.outerjoin(TransactionSplit, TransactionSplit.transaction_id == Transaction.id)


def has_category(category_id) -> ColumnElement[bool]:
    """True for transactions in ``category_id`` directly or through a split.

    For row-level transaction lists (no allocation join needed).
    """
    return or_(
        Transaction.category_id == category_id,
        Transaction.id.in_(
            select(TransactionSplit.transaction_id).where(TransactionSplit.category_id == category_id)
        ),
    )


def spending_filters(
    start: date,
    end: date,
    txn_type: TransactionType = TransactionType.expense,
) -> list[ColumnElement[bool]]:
    """Conditions for visible, non-transfer transactions in ``[start, end)``.

    The caller's query must join ``Account`` on ``Transaction.account_id``.
    """
    return [
        Transaction.type == txn_type,
        Transaction.date >= start,
        Transaction.date < end,
        Transaction.deleted_at == None,  # noqa: E711
        Transaction.is_hidden.is_(False),
        Transaction.transfer_account_id == None,  # noqa: E711
        Account.type.not_in(LIABILITY_ACCOUNT_TYPES),
    ]


async def sum_spending(
    db: AsyncSession,
    start: date,
    end: date,
    *extra: ColumnElement[bool],
    txn_type: TransactionType = TransactionType.expense,
) -> Decimal:
    """Total of matching transactions in ``[start, end)``, narrowed by ``extra``.

    Category conditions in ``extra`` must use ``ALLOCATED_CATEGORY_ID`` so
    each split counts toward its own category.
    """
    result = await db.execute(
        with_allocations(
            select(func.coalesce(func.sum(ALLOCATED_AMOUNT), Decimal("0")))
            .select_from(Transaction)
            .join(Account, Transaction.account_id == Account.id)
        ).where(*spending_filters(start, end, txn_type), *extra)
    )
    return result.scalar() or Decimal("0")
