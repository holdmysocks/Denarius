"""Regression tests for the transaction-entry review fixes."""

import asyncio
import re
import unittest
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.config import Settings
from app.models.account import Account, AccountType
from app.models.attachment import Attachment
from app.models.recurring_item import RecurringFrequency, RecurringItem, RecurringType
from app.models.transaction import Transaction, TransactionSplit, TransactionType
from app.routers import transactions as txn_router
from app.schemas.transaction import PayeeSuggestion, TransactionCreate, TransactionUpdate
from app.schemas.transaction_rule import MAX_RULE_PRIORITY, RuleCreate, RuleUpdate
from app.services import receipt_storage
from app.services.recurring_service import find_and_attach_recurring, update_recurring_item

REPO_ROOT = Path(__file__).resolve().parents[3]


def run(coro):
    return asyncio.run(coro)


class _Rows:
    def __init__(self, rows):
        self.rows = list(rows)

    def scalars(self):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None


class _Database:
    """Answers ``execute`` from a queue and ``get`` from a dict of objects."""

    def __init__(self, *results, objects=None):
        self.results = list(results)
        self.objects = objects or {}
        self.added = []
        self.events = []

    async def execute(self, statement):
        return _Rows(self.results.pop(0))

    async def get(self, model, key):
        return self.objects.get(key)

    def add(self, value):
        self.added.append(value)

    async def flush(self):
        pass

    async def commit(self):
        self.events.append("commit")


def _create(**overrides) -> TransactionCreate:
    values = {
        "account_id": uuid.uuid4(),
        "amount": "10.00",
        "type": "expense",
        "date": "2026-11-21",
        **overrides,
    }
    return TransactionCreate(**values)


class MoneyPrecisionTests(unittest.TestCase):
    def test_more_than_two_decimal_places_is_rejected(self):
        for amount in ("3.335", "0.001", 10.999):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                _create(amount=amount)

    def test_two_places_trailing_zeros_and_floats_are_accepted(self):
        self.assertEqual(_create(amount="10.100").amount, Decimal("10.10"))
        self.assertEqual(_create(amount=3.33).amount, Decimal("3.33"))
        self.assertEqual(_create(amount=7).amount, Decimal("7.00"))

    def test_splits_that_only_add_up_before_rounding_are_rejected(self):
        splits = [{"category_id": uuid.uuid4(), "amount": a} for a in ("3.335", "3.335", "3.33")]
        with self.assertRaises(ValidationError):
            _create(splits=splits)

    def test_rule_amounts_are_limited_to_cents(self):
        with self.assertRaises(ValidationError):
            RuleCreate(pattern="x", category_id=uuid.uuid4(), amount_min="1.234")
        self.assertEqual(
            RuleCreate(pattern="x", category_id=uuid.uuid4(), amount_min="0").amount_min,
            Decimal("0.00"),
        )


class RulePriorityTests(unittest.TestCase):
    def test_priority_must_fit_the_integer_column(self):
        for priority in (2**31, MAX_RULE_PRIORITY + 1, -1):
            with self.subTest(priority=priority):
                with self.assertRaises(ValidationError):
                    RuleCreate(pattern="x", category_id=uuid.uuid4(), priority=priority)
                with self.assertRaises(ValidationError):
                    RuleUpdate(priority=priority)
        self.assertEqual(RuleUpdate(priority=MAX_RULE_PRIORITY).priority, MAX_RULE_PRIORITY)
        self.assertIsNone(RuleCreate(pattern="x", category_id=uuid.uuid4()).priority)


class UploadLimitTests(unittest.TestCase):
    def test_setting_cannot_exceed_what_nginx_lets_through(self):
        conf = (REPO_ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
        nginx_mb = int(re.search(r"client_max_body_size\s+(\d+)M;", conf).group(1))
        ceiling = next(
            m.le for m in Settings.model_fields["RECEIPT_MAX_UPLOAD_MB"].metadata if hasattr(m, "le")
        )
        # Strictly below: the multipart body is larger than the file itself.
        self.assertLess(ceiling, nginx_mb)
        self.assertEqual(Settings.model_fields["RECEIPT_MAX_UPLOAD_MB"].default, 15)
        with self.assertRaises(ValidationError):
            Settings(RECEIPT_MAX_UPLOAD_MB=nginx_mb)


@patch.object(txn_router, "lock_accounts", new=AsyncMock())
@patch.object(txn_router, "detach_recurring", new=AsyncMock())
class ReceiptCleanupOnDeleteTests(unittest.TestCase):
    def _fixture(self):
        account = Account(
            id=uuid.uuid4(), name="Checking", type=AccountType.checking,
            current_balance=Decimal("50.00"), initial_balance=Decimal("0.00"),
        )
        txn = Transaction(
            id=uuid.uuid4(), account_id=account.id, created_by=uuid.uuid4(),
            amount=Decimal("10.00"), type=TransactionType.expense, date=date(2026, 11, 2),
        )
        attachment = Attachment(
            id=uuid.uuid4(), user_id=uuid.uuid4(), transaction_id=txn.id,
            stored_filename="abc.jpg", content_type="image/jpeg", size_bytes=1,
        )
        return account, txn, attachment

    def test_delete_soft_deletes_receipts_then_removes_files_after_commit(self):
        account, txn, attachment = self._fixture()
        db = _Database([attachment], objects={account.id: account})

        def delete_file(name):
            db.events.append(("delete_file", name))

        with patch.object(txn_router, "_get_or_404", new=AsyncMock(return_value=txn)), \
                patch.object(receipt_storage, "delete_file", side_effect=delete_file):
            run(txn_router.delete_transaction(txn.id, db=db, current_user=SimpleNamespace()))

        self.assertIsNotNone(txn.deleted_at)
        self.assertEqual(attachment.deleted_at, txn.deleted_at)
        self.assertEqual(account.current_balance, Decimal("60.00"))
        self.assertEqual(db.events, ["commit", ("delete_file", "abc.jpg")])

    def test_bulk_delete_collects_files_from_every_transaction(self):
        account, txn, attachment = self._fixture()
        db = _Database([txn], [attachment], objects={account.id: account})
        with patch.object(receipt_storage, "delete_file") as delete_file:
            run(
                txn_router.bulk_delete(
                    SimpleNamespace(ids=[txn.id]), db=db, current_user=SimpleNamespace()
                )
            )
        delete_file.assert_called_once_with("abc.jpg")
        self.assertIsNotNone(attachment.deleted_at)

    def test_files_survive_when_the_commit_fails(self):
        account, txn, attachment = self._fixture()
        db = _Database([attachment], objects={account.id: account})
        db.commit = AsyncMock(side_effect=RuntimeError("commit failed"))
        with patch.object(txn_router, "_get_or_404", new=AsyncMock(return_value=txn)), \
                patch.object(receipt_storage, "delete_file") as delete_file:
            with self.assertRaises(RuntimeError):
                run(txn_router.delete_transaction(txn.id, db=db, current_user=SimpleNamespace()))
        delete_file.assert_not_called()

    def test_a_missing_file_does_not_raise(self):
        txn_router._remove_receipt_files([receipt_storage.new_stored_filename()])


class _Patched:
    """create/update_transaction with everything but the logic under test stubbed."""

    def setUp(self):
        self.account = Account(
            id=uuid.uuid4(), name="Checking", type=AccountType.checking,
            current_balance=Decimal("100.00"), initial_balance=Decimal("0.00"),
        )
        self.find_match = AsyncMock(return_value=None)
        self.conflict = AsyncMock(return_value=None)
        self.attach = AsyncMock()
        patches = [
            patch.object(txn_router.rule_service, "find_match", new=self.find_match),
            patch.object(txn_router, "_once_per_month_conflict", new=self.conflict),
            patch.object(
                txn_router, "_validate_transaction_references",
                new=AsyncMock(return_value=self.account),
            ),
            patch.object(txn_router, "lock_accounts", new=AsyncMock()),
            patch.object(txn_router, "find_and_attach_recurring", new=self.attach),
            patch.object(txn_router, "update_recurring_item", new=AsyncMock()),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)


class RuleCategoryConflictTests(_Patched, unittest.TestCase):
    def _post(self, data):
        db = _Database(objects={self.account.id: self.account})
        with patch.object(txn_router, "_get_or_404", new=AsyncMock(side_effect=lambda *_: db.added[0])):
            return run(
                txn_router.create_transaction(data, db=db, current_user=SimpleNamespace(id=uuid.uuid4()))
            )

    def test_rule_category_already_used_this_month_saves_uncategorised(self):
        rent, expense_account = uuid.uuid4(), uuid.uuid4()
        self.find_match.return_value = SimpleNamespace(
            category_id=rent, expense_account_id=expense_account
        )
        self.conflict.return_value = SimpleNamespace(name="Rent")

        txn = self._post(_create(account_id=self.account.id, description="Landlord"))

        self.assertIsNone(txn.category_id)
        self.assertIsNone(txn.expense_account_id)
        self.assertEqual(self.account.current_balance, Decimal("90.00"))

    def test_rule_category_without_conflict_is_applied(self):
        rent = uuid.uuid4()
        self.find_match.return_value = SimpleNamespace(category_id=rent, expense_account_id=None)

        txn = self._post(_create(account_id=self.account.id, description="Landlord"))

        self.assertEqual(txn.category_id, rent)

    def test_explicit_category_still_conflicts(self):
        self.conflict.return_value = SimpleNamespace(name="Rent")
        with self.assertRaises(HTTPException) as raised:
            self._post(_create(account_id=self.account.id, category_id=uuid.uuid4()))
        self.assertEqual(raised.exception.status_code, 409)
        self.find_match.assert_not_awaited()


class SplitOncePerMonthOnUpdateTests(_Patched, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.rent, self.utilities = uuid.uuid4(), uuid.uuid4()
        self.txn = Transaction(
            id=uuid.uuid4(), account_id=self.account.id, created_by=uuid.uuid4(),
            amount=Decimal("10.00"), type=TransactionType.expense, date=date(2026, 10, 30),
        )
        self.txn.splits = [
            TransactionSplit(category_id=self.rent, amount=Decimal("6.00")),
            TransactionSplit(category_id=self.utilities, amount=Decimal("4.00")),
        ]

    def _put(self, data):
        db = _Database(objects={self.account.id: self.account})
        with patch.object(txn_router, "_get_or_404", new=AsyncMock(return_value=self.txn)):
            return run(
                txn_router.update_transaction(self.txn.id, data, db=db, current_user=SimpleNamespace())
            )

    def _checked(self):
        return [call.args[0] for call in self.conflict.await_args_list]

    def test_moving_the_date_rechecks_existing_splits(self):
        self._put(TransactionUpdate(date=date(2026, 11, 2)))
        self.assertEqual(self._checked(), [self.rent, self.utilities])
        self.assertEqual(self.conflict.await_args_list[0].args[1], date(2026, 11, 2))

    def test_moving_the_date_into_a_used_month_conflicts(self):
        self.conflict.return_value = SimpleNamespace(name="Rent")
        with self.assertRaises(HTTPException) as raised:
            self._put(TransactionUpdate(date=date(2026, 11, 2)))
        self.assertEqual(raised.exception.status_code, 409)

    def test_unrelated_edit_does_not_recheck_splits(self):
        self._put(TransactionUpdate(notes="paid in cash"))
        self.assertEqual(self._checked(), [])


class SplitRecurringLinkTests(unittest.TestCase):
    def _item(self, category_id):
        return RecurringItem(
            id=uuid.uuid4(), name="Rent", account_id=uuid.uuid4(), created_by=uuid.uuid4(),
            category_id=category_id, amount=Decimal("900.00"), type=RecurringType.bill,
            frequency=RecurringFrequency.monthly, next_due_date=date(2026, 11, 1),
        )

    def _split_txn(self, *parts):
        txn = Transaction(
            account_id=uuid.uuid4(), created_by=uuid.uuid4(),
            amount=sum((amount for _, amount in parts), Decimal("0")),
            type=TransactionType.expense, date=date(2026, 11, 2),
        )
        txn.splits = [TransactionSplit(category_id=c, amount=a) for c, a in parts]
        return txn

    def test_split_links_to_the_once_per_month_item_exactly_once(self):
        rent, utilities = uuid.uuid4(), uuid.uuid4()
        item = self._item(rent)
        txn = self._split_txn((utilities, Decimal("100.00")), (rent, Decimal("900.00")))

        matched = run(find_and_attach_recurring(txn, _Database([item])))

        self.assertIs(matched, item)
        self.assertEqual(txn.recurring_item_id, item.id)
        self.assertEqual(item.next_due_date, date(2026, 12, 1))
        self.assertEqual(item.last_paid_amount, Decimal("900.00"))
        self.assertEqual(item.last_paid_transaction_id, txn.id)

    def test_two_matching_splits_link_only_the_first(self):
        rent, utilities = uuid.uuid4(), uuid.uuid4()
        rent_item, utilities_item = self._item(rent), self._item(utilities)
        txn = self._split_txn((rent, Decimal("900.00")), (utilities, Decimal("100.00")))

        matched = run(find_and_attach_recurring(txn, _Database([utilities_item, rent_item])))

        self.assertIs(matched, rent_item)
        self.assertEqual(utilities_item.next_due_date, date(2026, 11, 1))

    def test_editing_a_linked_split_keeps_the_item_at_its_share(self):
        rent, utilities = uuid.uuid4(), uuid.uuid4()
        item = self._item(rent)
        txn = self._split_txn((rent, Decimal("950.00")), (utilities, Decimal("100.00")))
        txn.id = uuid.uuid4()
        txn.recurring_item_id = item.id
        item.last_paid_transaction_id = txn.id

        run(update_recurring_item(txn, _Database(objects={item.id: item})))

        self.assertEqual(item.amount, Decimal("950.00"))
        self.assertEqual(item.last_paid_amount, Decimal("950.00"))


class PayeeSuggestionTests(unittest.TestCase):
    def test_deleted_or_inactive_references_are_blanked(self):
        live_cat, dead_cat = uuid.uuid4(), uuid.uuid4()
        live_acct, dead_acct = uuid.uuid4(), uuid.uuid4()
        dead_expense = uuid.uuid4()

        def suggestion(category_id, account_id, expense_account_id=None):
            return PayeeSuggestion(
                description="Shop", type="expense", category_id=category_id,
                account_id=account_id, expense_account_id=expense_account_id,
                last_used=date(2026, 11, 2),
            )

        suggestions = [
            suggestion(live_cat, live_acct),
            suggestion(dead_cat, dead_acct, dead_expense),
        ]
        # Queries run in order: categories, accounts, expense accounts.
        db = _Database([live_cat], [live_acct], [])

        kept, blanked = run(txn_router._drop_unusable_references(suggestions, db))

        self.assertEqual((kept.category_id, kept.account_id), (live_cat, live_acct))
        self.assertEqual(
            (blanked.category_id, blanked.account_id, blanked.expense_account_id),
            (None, None, None),
        )

    def test_lookups_filter_on_deleted_and_inactive(self):
        import inspect

        source = inspect.getsource(txn_router._drop_unusable_references) + inspect.getsource(
            txn_router._live_ids
        )
        self.assertIn("deleted_at == None", source)
        self.assertIn("Account.is_active == True", source)


class BackupScriptTests(unittest.TestCase):
    def test_receipt_copy_failure_is_not_fatal(self):
        script = (REPO_ROOT / "backup" / "backup.sh").read_text(encoding="utf-8")
        # A bare cp under `set -e` aborts the run; it must be an `if` condition.
        self.assertRegex(script, r"if cp -p \"\$\{src\}\"")
        self.assertNotRegex(script, r"(?m)^\s*cp -p ")
        self.assertIn("WARNING: could not copy receipt", script)


if __name__ == "__main__":
    unittest.main()
