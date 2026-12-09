"""Auto-categorisation rules.

A rule matches a transaction by its description (the payee) and, optionally,
an amount range. It applies to transactions of its category's type and only
ever fills in what is missing: rules never overwrite a category the user (or
a shortcut) chose.
"""
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.category import Category, CategoryType
from app.models.expense_account import ExpenseAccount
from app.models.transaction import Transaction, TransactionSplit, TransactionType
from app.models.transaction_rule import TransactionRule


@dataclass(frozen=True)
class RuleMatch:
    rule_id: uuid.UUID
    category_id: uuid.UUID
    account_id: uuid.UUID | None = None
    expense_account_id: uuid.UUID | None = None


def _normalise(text: str | None) -> str:
    return " ".join((text or "").casefold().split())


def rule_matches(rule, description: str | None, amount: Decimal | None) -> bool:
    """Case-insensitive description test plus the optional amount range.

    A rule with an amount range does not match when the amount is unknown.
    """
    text = _normalise(description)
    pattern = _normalise(rule.pattern)
    if not text or not pattern:
        return False
    if rule.match_type == "equals":
        hit = text == pattern
    elif rule.match_type == "starts_with":
        hit = text.startswith(pattern)
    else:
        hit = pattern in text
    if not hit:
        return False
    if rule.amount_min is not None or rule.amount_max is not None:
        if amount is None:
            return False
        if rule.amount_min is not None and amount < rule.amount_min:
            return False
        if rule.amount_max is not None and amount > rule.amount_max:
            return False
    return True


def pick_rule(rules: Iterable, description: str | None, amount: Decimal | None):
    """First match from rules already sorted by priority."""
    for rule in rules:
        if rule_matches(rule, description, amount):
            return rule
    return None


async def active_rules(db: AsyncSession, txn_type: TransactionType) -> list[TransactionRule]:
    """Enabled rules whose category is live and of ``txn_type``, best first."""
    if txn_type not in (TransactionType.expense, TransactionType.income):
        return []
    result = await db.execute(
        select(TransactionRule)
        .join(Category, TransactionRule.category_id == Category.id)
        .where(
            TransactionRule.deleted_at.is_(None),
            TransactionRule.is_enabled.is_(True),
            Category.deleted_at.is_(None),
            Category.type == CategoryType(txn_type.value),
        )
        .order_by(TransactionRule.priority, TransactionRule.created_at)
    )
    return list(result.scalars().all())


def to_match(rule: TransactionRule) -> RuleMatch:
    """What the rule fills in, dropping an account or expense account that is
    no longer usable."""
    account = rule.account
    expense_account = rule.expense_account
    return RuleMatch(
        rule_id=rule.id,
        category_id=rule.category_id,
        account_id=(
            account.id
            if account is not None and account.deleted_at is None and account.is_active
            else None
        ),
        expense_account_id=(
            expense_account.id
            if expense_account is not None and expense_account.deleted_at is None
            else None
        ),
    )


async def find_match(
    db: AsyncSession,
    description: str | None,
    amount: Decimal | None,
    txn_type: TransactionType,
) -> RuleMatch | None:
    if not _normalise(description):
        return None
    rule = pick_rule(await active_rules(db, txn_type), description, amount)
    return to_match(rule) if rule is not None else None


async def next_priority(db: AsyncSession) -> int:
    highest = await db.scalar(
        select(func.max(TransactionRule.priority)).where(TransactionRule.deleted_at.is_(None))
    )
    return (highest if highest is not None else -1) + 1


async def apply_to_existing(
    db: AsyncSession,
    *,
    rule_id: uuid.UUID | None = None,
    dry_run: bool = False,
) -> int:
    """Categorise existing uncategorised transactions; return how many match.

    Only the category (and a missing expense account) is filled in. The
    account is left alone, so no balance changes, and split, transfer and
    paired transactions are skipped. Once-per-month categories are skipped as
    well: bulk-filing several payments into one would bypass that check.
    With ``rule_id`` only that rule is considered. Caller commits.
    """
    has_split = select(TransactionSplit.id).where(TransactionSplit.transaction_id == Transaction.id).exists()
    candidates = (
        await db.execute(
            select(Transaction).where(
                Transaction.category_id.is_(None),
                Transaction.deleted_at.is_(None),
                Transaction.transfer_account_id.is_(None),
                Transaction.paired_transaction_id.is_(None),
                Transaction.type.in_((TransactionType.expense, TransactionType.income)),
                Transaction.description.is_not(None),
                ~has_split,
            )
        )
    ).scalars().all()

    rules_by_type: dict[TransactionType, list[TransactionRule]] = {}
    count = 0
    for txn in candidates:
        if txn.type not in rules_by_type:
            rules = [r for r in await active_rules(db, txn.type) if not r.category.once_per_month]
            if rule_id is not None:
                rules = [r for r in rules if r.id == rule_id]
            rules_by_type[txn.type] = rules
        rule = pick_rule(rules_by_type[txn.type], txn.description, txn.amount)
        if rule is None:
            continue
        count += 1
        if not dry_run:
            match = to_match(rule)
            txn.category_id = match.category_id
            if txn.expense_account_id is None and match.expense_account_id is not None:
                txn.expense_account_id = match.expense_account_id
    return count


async def validate_references(
    db: AsyncSession,
    *,
    category_id: uuid.UUID,
    account_id: uuid.UUID | None,
    expense_account_id: uuid.UUID | None,
) -> str | None:
    """Return an error message if a rule points at something unusable."""
    category = await db.scalar(
        select(Category).where(Category.id == category_id, Category.deleted_at.is_(None))
    )
    if category is None:
        return "Category not found"
    if category.type not in (CategoryType.expense, CategoryType.income):
        return "Rules can only assign income or expense categories"
    if account_id is not None:
        account = await db.scalar(
            select(Account).where(
                Account.id == account_id, Account.deleted_at.is_(None), Account.is_active.is_(True)
            )
        )
        if account is None:
            return "Account not found"
    if expense_account_id is not None:
        expense_account = await db.scalar(
            select(ExpenseAccount).where(
                ExpenseAccount.id == expense_account_id, ExpenseAccount.deleted_at.is_(None)
            )
        )
        if expense_account is None:
            return "Expense account not found"
    return None
