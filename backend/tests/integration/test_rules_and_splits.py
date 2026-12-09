"""PostgreSQL tests for auto-categorisation rules, payee suggestions and splits."""
import os
import unittest
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import delete, update

from app.database import AsyncSessionLocal, engine
from app.models.account import Account, AccountType
from app.models.budget import Budget
from app.models.category import Category, CategoryType
from app.models.expense_account import ExpenseAccount
from app.models.transaction import Transaction, TransactionType
from app.models.transaction_rule import TransactionRule
from app.models.user import User, UserRole
from app.routers.budgets import _budgets_with_spent
from app.routers.reports import monthly_trend, spending_by_category
from app.routers.rules import apply_rules, create_rule, preview_apply, reorder_rules
from app.routers.transactions import (
    create_transaction,
    delete_transaction,
    export_transactions,
    list_payees,
    list_transactions,
    update_transaction,
)
from app.schemas.transaction import TransactionCreate, TransactionUpdate
from app.schemas.transaction_rule import RuleCreate, RuleReorder
from app.services import shortcut_service
from app.services.spending import ALLOCATED_CATEGORY_ID, sum_spending

# A month no other test writes to, so totals here are exact.
MONTH = date(2031, 3, 1)
NEXT_MONTH = date(2031, 4, 1)
DAY = date(2031, 3, 10)


@unittest.skipUnless(
    os.getenv("RUN_DATABASE_TESTS") == "1",
    "PostgreSQL integration tests are enabled in CI",
)
class RulesAndSplitsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = AsyncSessionLocal()
        self.suffix = uuid.uuid4().hex
        self.tag = self.suffix[:10].upper()
        self.user = User(
            username=f"ci-{self.suffix}",
            email=f"ci-{self.suffix}@example.test",
            password_hash="not-used-by-this-test",
            role=UserRole.member,
            is_active=True,
        )
        self.checking = Account(
            name=f"Checking {self.suffix}", type=AccountType.checking,
            current_balance=Decimal("1000.00"), initial_balance=Decimal("1000.00"), is_active=True,
        )
        self.card = Account(
            name=f"Card {self.suffix}", type=AccountType.credit_card,
            current_balance=Decimal("0.00"), initial_balance=Decimal("0.00"), is_active=True,
        )
        self.food = Category(name=f"Food {self.suffix}", type=CategoryType.expense)
        self.home = Category(name=f"Home {self.suffix}", type=CategoryType.expense)
        self.salary = Category(name=f"Salary {self.suffix}", type=CategoryType.income)
        self.db.add_all([self.user, self.checking, self.card, self.food, self.home, self.salary])
        await self.db.commit()
        # Plain ids: after a rollback the ORM objects are expired.
        self.category_ids = [self.food.id, self.home.id, self.salary.id]
        self.account_ids = [self.checking.id, self.card.id]

    async def asyncTearDown(self):
        # Leave no live rules or March 2031 transactions behind for other tests.
        await self.db.rollback()
        now = datetime.now(timezone.utc)
        await self.db.execute(
            update(TransactionRule)
            .where(TransactionRule.category_id.in_(self.category_ids))
            .values(deleted_at=now)
        )
        await self.db.execute(
            update(Transaction).where(Transaction.account_id.in_(self.account_ids)).values(deleted_at=now)
        )
        await self.db.execute(delete(Budget).where(Budget.category_id.in_(self.category_ids)))
        await self.db.commit()
        await self.db.close()
        await engine.dispose()

    async def _add(self, amount, description=None, **extra):
        values = dict(
            account_id=self.checking.id, amount=Decimal(amount),
            type=TransactionType.expense, description=description, date=DAY,
        )
        values.update(extra)
        return await create_transaction(TransactionCreate(**values), db=self.db, current_user=self.user)

    async def _balance(self, account=None):
        account = account or self.checking
        await self.db.refresh(account)
        return account.current_balance

    def _split(self, food, home):
        return [
            {"category_id": self.food.id, "amount": Decimal(food), "notes": "groceries"},
            {"category_id": self.home.id, "amount": Decimal(home)},
        ]

    async def _spent(self, category):
        return await sum_spending(self.db, MONTH, NEXT_MONTH, ALLOCATED_CATEGORY_ID == category.id)

    # ---- splits ----

    async def test_split_moves_the_balance_once_and_attributes_each_category(self):
        txn = await self._add("100.00", f"Superstore {self.tag}", splits=self._split("60.00", "40.00"))

        self.assertEqual(await self._balance(), Decimal("900.00"))
        self.assertIsNone(txn.category_id)
        self.assertEqual([s.amount for s in txn.splits], [Decimal("60.00"), Decimal("40.00")])
        self.assertEqual(txn.splits[0].category.id, self.food.id)
        self.assertEqual(txn.splits[0].notes, "groceries")

        await self._add("5.00", f"Bakery {self.tag}", category_id=self.food.id)
        self.assertEqual(await self._spent(self.food), Decimal("65.00"))
        self.assertEqual(await self._spent(self.home), Decimal("40.00"))
        # The month's total counts the split transaction once.
        month_total = await sum_spending(
            self.db, MONTH, NEXT_MONTH, Transaction.account_id == self.checking.id
        )
        self.assertEqual(month_total, Decimal("105.00"))

        self.db.add(Budget(category_id=self.food.id, month=MONTH, amount=Decimal("200.00")))
        await self.db.commit()
        budget = next(b for b in await _budgets_with_spent(MONTH, self.db) if b.category_id == self.food.id)
        self.assertEqual(budget.actual_spent, Decimal("65.00"))

        report = await spending_by_category(MONTH, date(2031, 3, 31), self.db, self.user)
        totals = {row.category_id: row.total for row in report}
        self.assertEqual(totals[str(self.food.id)], Decimal("65.00"))
        self.assertEqual(totals[str(self.home.id)], Decimal("40.00"))

        trend = await monthly_trend(months=60, category_id=str(self.home.id), db=self.db, current_user=self.user)
        self.assertEqual({row.month: row.total for row in trend}["2031-03"], Decimal("40.00"))

    async def test_category_filter_and_csv_export_see_splits(self):
        txn = await self._add("100.00", f"Superstore {self.tag}", splits=self._split("60.00", "40.00"))

        page = await list_transactions(
            page=1, limit=50, account_id=self.checking.id, category_id=self.home.id, type=None,
            search=None, start_date=None, end_date=None, expense_account_id=None,
            db=self.db, current_user=self.user,
        )
        self.assertEqual([t.id for t in page.items], [txn.id])

        async def csv_rows(category_id=None):
            response = await export_transactions(
                account_id=self.checking.id, category_id=category_id, expense_account_id=None,
                type=None, search=None, start_date=None, end_date=None,
                db=self.db, current_user=self.user,
            )
            body = "".join([chunk async for chunk in response.body_iterator])
            return [line.split(",") for line in body.strip().splitlines()[1:]]

        rows = await csv_rows()
        self.assertEqual(
            sorted((row[3], row[4]) for row in rows),
            sorted([("60.00", self.food.name), ("40.00", self.home.name)]),
        )
        self.assertEqual([(row[3], row[4]) for row in await csv_rows(self.home.id)], [("40.00", self.home.name)])

    async def test_editing_and_removing_splits(self):
        txn = await self._add("100.00", f"Superstore {self.tag}", splits=self._split("60.00", "40.00"))
        txn_id = txn.id

        # Changing the total without new splits would leave them inconsistent.
        # Both rejections happen before anything is modified.
        with self.assertRaises(HTTPException) as raised:
            await update_transaction(txn_id, TransactionUpdate(amount=Decimal("120.00")), db=self.db, current_user=self.user)
        self.assertEqual(raised.exception.status_code, 400)

        with self.assertRaises(HTTPException):
            await update_transaction(
                txn_id,
                TransactionUpdate(amount=Decimal("120.00"), splits=self._split("60.00", "40.00")),
                db=self.db, current_user=self.user,
            )

        updated = await update_transaction(
            txn_id,
            TransactionUpdate(amount=Decimal("120.00"), splits=self._split("70.00", "50.00")),
            db=self.db, current_user=self.user,
        )
        self.assertEqual([s.amount for s in updated.splits], [Decimal("70.00"), Decimal("50.00")])
        self.assertEqual(await self._balance(), Decimal("880.00"))
        self.assertEqual(await self._spent(self.food), Decimal("70.00"))

        # Picking one category replaces the split.
        single = await update_transaction(
            txn_id, TransactionUpdate(category_id=self.home.id), db=self.db, current_user=self.user
        )
        self.assertEqual(single.splits, [])
        self.assertEqual(await self._spent(self.home), Decimal("120.00"))
        self.assertEqual(await self._spent(self.food), Decimal("0"))

        resplit = await update_transaction(
            txn_id,
            TransactionUpdate(category_id=None, splits=self._split("100.00", "20.00")),
            db=self.db, current_user=self.user,
        )
        self.assertIsNone(resplit.category_id)
        await delete_transaction(txn_id, db=self.db, current_user=self.user)
        self.assertEqual(await self._balance(), Decimal("1000.00"))
        self.assertEqual(await self._spent(self.food), Decimal("0"))

    async def test_split_categories_must_match_the_transaction_type(self):
        with self.assertRaises(HTTPException) as raised:
            await self._add(
                "100.00",
                splits=[
                    {"category_id": self.food.id, "amount": Decimal("60.00")},
                    {"category_id": self.salary.id, "amount": Decimal("40.00")},
                ],
            )
        self.assertEqual(raised.exception.status_code, 400)
        await self.db.rollback()
        self.assertEqual(await self._balance(), Decimal("1000.00"))

    # ---- rules ----

    async def _rule(self, pattern, category, **extra):
        return await create_rule(
            RuleCreate(pattern=pattern, category_id=category.id, **extra), db=self.db, current_user=self.user
        )

    async def test_rules_fill_in_a_missing_category_only(self):
        envelope = ExpenseAccount(name=f"Envelope {self.suffix}")
        self.db.add(envelope)
        await self.db.commit()
        await self._rule(f"lidl {self.tag}", self.food, expense_account_id=envelope.id)

        matched = await self._add("42.50", f"LIDL {self.tag} Dublin")
        self.assertEqual(matched.category_id, self.food.id)
        self.assertEqual(matched.expense_account_id, envelope.id)

        chosen = await self._add("10.00", f"Lidl {self.tag}", category_id=self.home.id)
        self.assertEqual(chosen.category_id, self.home.id)

        other = await self._add("10.00", f"Aldi {self.tag}")
        self.assertIsNone(other.category_id)

        # An expense rule never touches income.
        income = await self._add("10.00", f"Lidl {self.tag} refund", type=TransactionType.income)
        self.assertIsNone(income.category_id)

    async def test_priority_amount_range_and_reorder(self):
        general = await self._rule(f"shell {self.tag}", self.home)
        small = await self._rule(f"shell {self.tag}", self.food, amount_max=Decimal("15.00"))
        self.assertGreater(small.priority, general.priority)

        self.assertEqual((await self._add("9.00", f"Shell {self.tag}")).category_id, self.home.id)
        await reorder_rules(RuleReorder(ids=[small.id, general.id]), db=self.db, current_user=self.user)
        self.assertEqual((await self._add("9.00", f"Shell {self.tag}")).category_id, self.food.id)
        self.assertEqual((await self._add("60.00", f"Shell {self.tag}")).category_id, self.home.id)

    async def test_apply_to_existing_previews_then_categorises(self):
        first = await self._add("12.00", f"Cafe {self.tag} one")
        second = await self._add("13.00", f"Cafe {self.tag} two")
        kept = await self._add("14.00", f"Cafe {self.tag} three", category_id=self.home.id)
        split = await self._add("20.00", f"Cafe {self.tag} four", splits=self._split("15.00", "5.00"))
        rule = await self._rule(f"cafe {self.tag}", self.food)

        preview = await preview_apply(rule_id=rule.id, db=self.db, current_user=self.user)
        self.assertEqual(preview.count, 2)
        await self.db.refresh(first)
        self.assertIsNone(first.category_id)

        applied = await apply_rules(rule_id=rule.id, db=self.db, current_user=self.user)
        self.assertEqual(applied.count, 2)
        for txn, expected in ((first, self.food.id), (second, self.food.id), (kept, self.home.id), (split, None)):
            await self.db.refresh(txn)
            self.assertEqual(txn.category_id, expected)
        # Categorising never moves money.
        self.assertEqual(await self._balance(), Decimal("941.00"))
        self.assertEqual((await preview_apply(rule_id=rule.id, db=self.db, current_user=self.user)).count, 0)

    async def test_shortcut_entries_use_rules_before_guessing(self):
        await self._rule(f"taxi {self.tag}", self.food, account_id=self.card.id)
        plan = shortcut_service.ShortcutPlan(
            txn_type=TransactionType.expense, ask_description=True, ask_category=False,
            ask_account=False, default_account_id=self.checking.id,
            default_category_id=self.home.id, auto_category=True, confirmation="notify",
        )

        account, category, _ = await shortcut_service.resolve_entry(
            None, None, f"Taxi {self.tag}", Decimal("18.00"), plan, self.db
        )
        self.assertEqual((account.id, category.id), (self.card.id, self.food.id))

        # A named account or category always wins over the rule.
        account, category, _ = await shortcut_service.resolve_entry(
            self.checking.name, None, f"Taxi {self.tag}", Decimal("18.00"), plan, self.db
        )
        self.assertEqual((account.id, category.id), (self.checking.id, self.food.id))
        account, category, _ = await shortcut_service.resolve_entry(
            None, self.home.name, f"Taxi {self.tag}", Decimal("18.00"), plan, self.db
        )
        self.assertEqual((account.id, category.id), (self.checking.id, self.home.id))

        # No rule: the old behaviour (default category) is unchanged.
        account, category, _ = await shortcut_service.resolve_entry(
            None, None, f"Bus {self.tag}", Decimal("3.00"), plan, self.db
        )
        self.assertEqual((account.id, category.id), (self.checking.id, self.home.id))

    # ---- payees ----

    async def test_payees_return_the_latest_use_of_each_description(self):
        await self._add("10.00", f"Bistro {self.tag}", category_id=self.home.id, date=date(2031, 3, 1))
        await self._add("11.00", f"bistro {self.tag} ", category_id=self.food.id, account_id=self.card.id, date=date(2031, 3, 5))
        await self._add("12.00", f"Bistro {self.tag}", date=date(2031, 3, 9))  # uncategorised: not preferred
        await self._add("9.00", f"Bookshop {self.tag}", category_id=self.home.id, date=date(2031, 3, 2))

        payees = await list_payees(q=self.tag.lower(), limit=8, db=self.db, current_user=self.user)
        self.assertEqual(
            [p.description.lower() for p in payees], [f"bistro {self.tag}".lower(), f"bookshop {self.tag}".lower()]
        )
        self.assertEqual(payees[0].category_id, self.food.id)
        self.assertEqual(payees[0].account_id, self.card.id)

        only = await list_payees(q=f"booksh%{self.tag}", limit=8, db=self.db, current_user=self.user)
        self.assertEqual(only, [])  # % is matched literally


if __name__ == "__main__":
    unittest.main()
