"""PostgreSQL tests for subscription suggestions, price drift and its push alert."""

import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from dateutil.relativedelta import relativedelta
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.database import AsyncSessionLocal, engine
from app.models.account import Account, AccountType
from app.models.budget import Budget
from app.models.category import Category, CategoryType
from app.models.push_subscription import NotificationLog, PushSubscription
from app.models.recurring_item import RecurringFrequency, RecurringItem, RecurringType
from app.models.subscription_dismissal import SubscriptionDismissal
from app.models.transaction import Transaction, TransactionType
from app.models.user import User, UserRole
from app.routers import subscriptions as router
from app.schemas.subscription import SuggestionCreateIn, SuggestionKeyIn
from app.services import alert_service, push_service
from app.utils.app_date import get_app_date


@unittest.skipUnless(os.getenv("RUN_DATABASE_TESTS") == "1", "PostgreSQL integration tests are enabled in CI")
class SubscriptionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await engine.dispose(close=False)
        self.db = AsyncSessionLocal()
        # Detection is household-wide: start from a clean slate so other
        # tests' rows cannot show up as suggestions, drift or alerts.
        await self.db.execute(delete(NotificationLog))
        await self.db.execute(delete(PushSubscription))
        await self.db.execute(delete(SubscriptionDismissal))
        await self.db.execute(delete(Budget))
        # Soft-delete, not just deactivate: paused items still suppress suggestions by name.
        await self.db.execute(
            RecurringItem.__table__.update().values(is_active=False, deleted_at=datetime.now(timezone.utc))
        )
        await self.db.execute(
            Transaction.__table__.update()
            .where(Transaction.deleted_at.is_(None))
            .values(deleted_at=datetime.now(timezone.utc))
        )
        await self.db.commit()

        self.suffix = uuid.uuid4().hex
        self.today = await get_app_date(self.db)
        self.user = User(
            username=f"subs-{self.suffix}", email=f"subs-{self.suffix}@example.com",
            password_hash="x", role=UserRole.member, is_active=True,
        )
        self.account = Account(
            name=f"Checking {self.suffix}", type=AccountType.checking,
            current_balance=Decimal("0"), initial_balance=Decimal("0"), is_active=True,
        )
        self.category = Category(name=f"Streaming {self.suffix}", type=CategoryType.expense)
        self.db.add_all([self.user, self.account, self.category])
        await self.db.flush()
        self.db.add(PushSubscription(
            user_id=self.user.id, endpoint=f"https://fcm.googleapis.com/fcm/send/{self.suffix}",
            p256dh="key", auth="auth",
        ))
        await self.db.commit()
        # Letters only: the detector drops tokens that contain digits.
        self.payee = "Streamflix " + "".join(chr(ord("a") + int(c, 16)) for c in self.suffix[:8])

    async def asyncTearDown(self):
        await self.db.close()
        await engine.dispose()

    def _txn(self, months_ago: int, amount: str, **kwargs) -> Transaction:
        defaults = dict(
            account_id=self.account.id, category_id=self.category.id, created_by=self.user.id,
            amount=Decimal(amount), type=TransactionType.expense, description=self.payee,
            date=self.today - timedelta(days=5) - relativedelta(months=months_ago),
        )
        defaults.update(kwargs)
        return Transaction(**defaults)

    async def _history(self, count=4, amount="12.99", **kwargs) -> list[Transaction]:
        txns = [self._txn(i, amount, **kwargs) for i in range(count)]
        self.db.add_all(txns)
        await self.db.commit()
        return txns

    async def _item(self, **kwargs) -> RecurringItem:
        defaults = dict(
            name=f"Gym {self.suffix}", account_id=self.account.id, created_by=self.user.id,
            amount=Decimal("30.00"), type=RecurringType.subscription,
            frequency=RecurringFrequency.monthly, next_due_date=self.today + timedelta(days=20),
        )
        defaults.update(kwargs)
        item = RecurringItem(**defaults)
        self.db.add(item)
        await self.db.commit()
        return item

    def _create_body(self, key: str, **kwargs) -> SuggestionCreateIn:
        defaults = dict(
            key=key, name="Streamflix", account_id=self.account.id, amount=Decimal("12.99"),
            type=RecurringType.subscription, frequency=RecurringFrequency.monthly,
            next_due_date=self.today + timedelta(days=25),
        )
        defaults.update(kwargs)
        return SuggestionCreateIn(**defaults)

    async def _suggestions(self):
        return await router.list_suggestions(db=self.db, current_user=self.user)

    async def _overview(self):
        return await router.overview(db=self.db, current_user=self.user)

    # ── suggestions ────────────────────────────────────────────────────────────

    async def test_repeating_expense_is_suggested_with_cadence_and_dates(self):
        txns = await self._history()
        (s,) = await self._suggestions()
        self.assertEqual(s.frequency, RecurringFrequency.monthly)
        self.assertEqual(s.typical_amount, 12.99)
        self.assertEqual(s.occurrences, 4)
        self.assertEqual(s.last_date, txns[0].date)
        self.assertEqual(s.next_expected_date, txns[0].date + relativedelta(months=1))
        self.assertEqual(s.account_id, self.account.id)
        self.assertEqual(s.category_id, self.category.id)
        self.assertFalse(s.category_conflict)

    async def test_soft_deleted_hidden_and_linked_history_is_not_suggested(self):
        item = await self._item()
        for kwargs in (
            {"deleted_at": datetime.now(timezone.utc)},
            {"is_hidden": True},
            {"recurring_item_id": item.id},
            {"type": TransactionType.income},
        ):
            with self.subTest(kwargs=list(kwargs)):
                txns = await self._history(**kwargs)
                self.assertEqual(await self._suggestions(), [])
                for t in txns:
                    t.deleted_at = datetime.now(timezone.utc)
                await self.db.commit()

    async def test_existing_recurring_item_by_name_or_keyword_suppresses_suggestion(self):
        await self._history()
        item = await self._item(name=self.payee.upper())
        self.assertEqual(await self._suggestions(), [])
        item.name = "Something else"
        await self.db.commit()
        self.assertEqual(len(await self._suggestions()), 1)
        item.keyword_match = self.payee.split()[0].lower()
        await self.db.commit()
        self.assertEqual(await self._suggestions(), [])

    async def test_ignore_is_persisted_and_can_be_restored(self):
        await self._history()
        (s,) = await self._suggestions()
        await router.ignore_suggestion(SuggestionKeyIn(key=s.key), db=self.db, current_user=self.user)
        self.assertEqual(await self._suggestions(), [])

        (dismissal,) = await router.list_dismissals(db=self.db, current_user=self.user)
        self.assertEqual((dismissal.kind, dismissal.key, dismissal.label), ("suggestion", s.key, self.payee))

        await router.restore_dismissal(dismissal.id, db=self.db, current_user=self.user)
        self.assertEqual(len(await self._suggestions()), 1)
        self.assertEqual(await router.list_dismissals(db=self.db, current_user=self.user), [])
        with self.assertRaises(HTTPException) as ctx:
            await router.restore_dismissal(dismissal.id, db=self.db, current_user=self.user)
        self.assertEqual(ctx.exception.status_code, 404)

        # Ignoring again after a restore works (the unique index only covers live rows).
        await router.ignore_suggestion(SuggestionKeyIn(key=s.key), db=self.db, current_user=self.user)
        self.assertEqual(await self._suggestions(), [])

    async def test_ignoring_an_unknown_suggestion_is_404(self):
        with self.assertRaises(HTTPException) as ctx:
            await router.ignore_suggestion(SuggestionKeyIn(key="nope|monthly"), db=self.db, current_user=self.user)
        self.assertEqual(ctx.exception.status_code, 404)

    async def test_create_from_suggestion_clears_it_without_linking_history(self):
        txns = await self._history()
        (s,) = await self._suggestions()
        out = await router.create_from_suggestion(
            self._create_body(s.key, category_id=self.category.id), db=self.db, current_user=self.user
        )
        self.assertEqual(out.last_paid_date, txns[0].date)
        self.assertIsNone(out.last_paid_transaction_id)
        # History is not linked: deleting an old payment must never rewind the due date.
        linked = (
            await self.db.execute(select(Transaction.id).where(Transaction.recurring_item_id == out.id))
        ).scalars().all()
        self.assertEqual(linked, [])
        self.assertEqual(await self._suggestions(), [])
        self.assertEqual(await router.list_dismissals(db=self.db, current_user=self.user), [])
        overview = await self._overview()
        self.assertEqual([i.id for i in overview.items], [out.id])
        self.assertIsNone(overview.items[0].drift)

    async def test_create_respects_once_per_month_category(self):
        self.category.once_per_month = True
        await self._item(category_id=self.category.id)
        await self._history()
        (s,) = await self._suggestions()
        self.assertTrue(s.category_conflict)
        self.assertIsNone(s.category_id)

        with self.assertRaises(HTTPException) as ctx:
            await router.create_from_suggestion(
                self._create_body(s.key, category_id=self.category.id), db=self.db, current_user=self.user
            )
        self.assertEqual(ctx.exception.status_code, 409)
        await self.db.rollback()
        # Rollback expires loaded rows; reload the ones the next request body reads.
        await self.db.refresh(self.account)
        await self.db.refresh(self.user)
        self.assertEqual(len(await self._suggestions()), 1)  # nothing was created or linked

        out = await router.create_from_suggestion(self._create_body(s.key), db=self.db, current_user=self.user)
        self.assertIsNone(out.category_id)

    # ── overview and drift ─────────────────────────────────────────────────────

    async def test_overview_totals_and_order(self):
        await self._item(name="Monthly", amount=Decimal("30.00"))
        await self._item(name="Weekly", amount=Decimal("10.00"), frequency=RecurringFrequency.weekly)
        await self._item(name="Yearly", amount=Decimal("120.00"), frequency=RecurringFrequency.annually,
                         type=RecurringType.bill)
        await self._item(name="Salary", amount=Decimal("5000.00"), type=RecurringType.income)
        await self._item(name="Paused", is_active=False)
        await self._item(name="Deleted", deleted_at=datetime.now(timezone.utc))

        o = await self._overview()
        self.assertEqual([i.name for i in o.items], ["Weekly", "Monthly", "Yearly"])
        self.assertEqual(o.total_yearly, 520 + 360 + 120)
        self.assertAlmostEqual(o.total_monthly, 83.33)
        self.assertEqual(o.drift_count, 0)

    async def _drifted_item(self, new="34.00", **kwargs) -> RecurringItem:
        item = await self._item(**kwargs)
        self.db.add_all([
            self._txn(2, "30.00", recurring_item_id=item.id),
            self._txn(1, "30.00", recurring_item_id=item.id),
            self._txn(0, new, recurring_item_id=item.id),
        ])
        await self.db.commit()
        return item

    async def test_drift_is_flagged_then_accepted(self):
        item = await self._drifted_item()
        o = await self._overview()
        drift = o.items[0].drift
        self.assertEqual(o.drift_count, 1)
        self.assertEqual((drift.old_amount, drift.new_amount, drift.direction), (30.0, 34.0, "increase"))
        self.assertEqual((drift.percent_change, drift.annual_impact), (13.3, 48.0))

        out = await router.accept_drift(item.id, db=self.db, current_user=self.user)
        self.assertEqual(out.amount, Decimal("34.00"))
        o = await self._overview()
        self.assertIsNone(o.items[0].drift)
        self.assertEqual(o.total_monthly, 34.0)
        with self.assertRaises(HTTPException) as ctx:
            await router.accept_drift(item.id, db=self.db, current_user=self.user)
        self.assertEqual(ctx.exception.status_code, 409)

    async def test_accept_widens_a_configured_range(self):
        item = await self._drifted_item(amount_min=Decimal("28.00"), amount_max=Decimal("32.00"))
        await router.accept_drift(item.id, db=self.db, current_user=self.user)
        await self.db.refresh(item)
        self.assertEqual((item.amount, item.amount_min, item.amount_max),
                         (Decimal("34.00"), Decimal("28.00"), Decimal("34.00")))

    async def test_dismissed_drift_stays_hidden_until_the_price_changes_again(self):
        item = await self._drifted_item()
        await router.dismiss_drift(item.id, db=self.db, current_user=self.user)
        self.assertIsNone((await self._overview()).items[0].drift)
        await self.db.refresh(item)
        self.assertEqual(item.amount, Decimal("30.00"))

        self.db.add(self._txn(0, "36.00", recurring_item_id=item.id, date=self.today))
        await self.db.commit()
        self.assertEqual((await self._overview()).items[0].drift.new_amount, 36.0)

    async def test_soft_deleted_payment_does_not_count_as_drift(self):
        item = await self._item()
        self.db.add(self._txn(0, "40.00", recurring_item_id=item.id, deleted_at=datetime.now(timezone.utc)))
        await self.db.commit()
        self.assertIsNone((await self._overview()).items[0].drift)

    # ── push alert ─────────────────────────────────────────────────────────────

    async def _run_alerts(self):
        sent = []
        with patch.object(push_service, "_send_one", side_effect=lambda sub, payload, *a: sent.append(payload)):
            await alert_service.send_pending_alerts(self.db, self.today)
        return sent

    async def test_price_increase_is_pushed_once_per_new_price(self):
        item = await self._drifted_item()
        first = await self._run_alerts()
        self.assertEqual(len(first), 1)
        self.assertIn("went up 13.3%", first[0])
        self.assertEqual(await self._run_alerts(), [])

        self.db.add(self._txn(0, "38.00", recurring_item_id=item.id, date=self.today))
        await self.db.commit()
        self.assertEqual(len(await self._run_alerts()), 1)

    async def test_decrease_dismissed_and_muted_changes_are_not_pushed(self):
        await self._drifted_item(new="25.00")
        self.assertEqual(await self._run_alerts(), [])

        item = await self._drifted_item(name=f"Other {self.suffix}")
        await router.dismiss_drift(item.id, db=self.db, current_user=self.user)
        self.assertEqual(await self._run_alerts(), [])

        await self._drifted_item(name=f"Third {self.suffix}")
        self.user.push_bills = False
        await self.db.commit()
        self.assertEqual(await self._run_alerts(), [])
