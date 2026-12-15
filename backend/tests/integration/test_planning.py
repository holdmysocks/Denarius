"""PostgreSQL tests for sinking funds, the cash-flow calendar and scenarios."""

import os
import unittest
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import delete, func, select

from app.database import AsyncSessionLocal, engine
from app.models.account import Account, AccountType
from app.models.budget import Budget
from app.models.category import Category, CategoryType
from app.models.extra_expense import ExtraExpense, ExtraExpenseFrequency
from app.models.mortgage_detail import MortgageDetail
from app.models.planning import FundContribution, Scenario, SinkingFund
from app.models.push_subscription import NotificationLog, PushSubscription
from app.models.recurring_item import RecurringFrequency, RecurringItem, RecurringType
from app.models.transaction import Transaction
from app.models.user import User, UserRole
from app.routers import cashflow, funds, scenarios
from app.schemas.planning import (
    ContributionCreate,
    FundCreate,
    FundUpdate,
    ProjectIn,
    ScenarioCreate,
    ScenarioUpdate,
    ThresholdIn,
)
from app.services import alert_service, push_service
from app.utils.app_date import get_app_date
from app.utils.date_utils import first_of_month

D = Decimal


@unittest.skipUnless(os.getenv("RUN_DATABASE_TESTS") == "1", "PostgreSQL integration tests are enabled in CI")
class PlanningTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await engine.dispose(close=False)
        self.db = AsyncSessionLocal()
        # Projections are household-wide: silence whatever earlier tests left.
        await self.db.execute(delete(NotificationLog))
        await self.db.execute(delete(PushSubscription))
        await self.db.execute(delete(Budget))
        await self.db.execute(delete(ExtraExpense))
        await self.db.execute(RecurringItem.__table__.update().values(is_active=False))
        await self.db.execute(Account.__table__.update().values(is_active=False, low_balance_threshold=None))
        await self.db.execute(SinkingFund.__table__.update().values(deleted_at=func.now()))
        await self.db.commit()

        self.suffix = uuid.uuid4().hex
        self.today = await get_app_date(self.db)
        self.user = User(
            username=f"plan-{self.suffix}", email=f"plan-{self.suffix}@example.com",
            password_hash="x", role=UserRole.member, is_active=True,
        )
        self.checking = Account(
            name=f"Checking {self.suffix}", type=AccountType.checking,
            current_balance=D("1000.00"), initial_balance=D("1000.00"), is_active=True,
        )
        self.savings = Account(
            name=f"Savings {self.suffix}", type=AccountType.savings,
            current_balance=D("5000.00"), initial_balance=D("5000.00"), is_active=True,
        )
        self.db.add_all([self.user, self.checking, self.savings])
        await self.db.commit()

    async def asyncTearDown(self):
        await self.db.close()
        await engine.dispose()

    def _item(self, name: str, amount: str, days: int, kind=RecurringType.bill, **kwargs) -> RecurringItem:
        defaults = dict(
            name=f"{name} {self.suffix}", account_id=self.checking.id, created_by=self.user.id,
            amount=D(amount), type=kind, frequency=RecurringFrequency.monthly,
            next_due_date=self.today + timedelta(days=days),
        )
        defaults.update(kwargs)
        return RecurringItem(**defaults)

    async def _new_fund(self, **kwargs):
        data = dict(name="Holiday", account_id=self.savings.id, target_amount=D("1200.00"))
        data.update(kwargs)
        return await funds.create_fund(FundCreate(**data), self.db, self.user)

    # ── Sinking funds ────────────────────────────────────────────────────────

    async def test_allocating_and_withdrawing_never_moves_real_money(self):
        fund = await self._new_fund(initial_allocation=D("200.00"))
        self.assertEqual(fund.allocated_amount, D("200.00"))
        self.assertEqual(fund.start_date, self.today)
        self.assertEqual(fund.status, "no_deadline")
        self.assertIsNone(fund.required_monthly)

        fund = await funds.add_contribution(
            fund.id, ContributionCreate(kind="allocate", amount=D("300.00")), self.db, self.user
        )
        fund = await funds.add_contribution(
            fund.id, ContributionCreate(kind="withdraw", amount=D("50.00"), note="Flights"), self.db, self.user
        )
        self.assertEqual(fund.allocated_amount, D("450.00"))
        self.assertEqual(fund.remaining, D("750.00"))
        self.assertEqual(fund.progress_percent, 37.5)

        history = await funds.list_contributions(fund.id, self.db, self.user)
        self.assertEqual(sorted(c.amount for c in history), [D("-50.00"), D("200.00"), D("300.00")])

        await self.db.refresh(self.savings)
        self.assertEqual(self.savings.current_balance, D("5000.00"))
        txns = await self.db.scalar(
            select(func.count()).select_from(Transaction).where(Transaction.account_id == self.savings.id)
        )
        self.assertEqual(txns, 0)

    async def test_cannot_withdraw_more_than_is_allocated(self):
        fund = await self._new_fund(initial_allocation=D("100.00"))
        with self.assertRaises(HTTPException) as ctx:
            await funds.add_contribution(
                fund.id, ContributionCreate(kind="withdraw", amount=D("100.01")), self.db, self.user
            )
        self.assertEqual(ctx.exception.status_code, 409)
        await self.db.rollback()
        overview = await funds.list_funds(self.db, self.user)
        self.assertEqual(overview.funds[0].allocated_amount, D("100.00"))

    async def test_overview_reports_requirement_and_over_allocation(self):
        target_date = self.today + timedelta(days=200)
        await self._new_fund(target_date=target_date, initial_allocation=D("600.00"))
        await self._new_fund(name="Car", account_id=self.checking.id, target_amount=D("3000"), initial_allocation=D("1500"))

        overview = await funds.list_funds(self.db, self.user)
        self.assertEqual(overview.total_allocated, D("2100.00"))
        holiday = next(f for f in overview.funds if f.name == "Holiday")
        self.assertEqual(holiday.status, "on_track")
        self.assertEqual(
            holiday.required_monthly * holiday.contributions_left >= D("600.00"), True
        )
        by_account = {a.account_id: a for a in overview.accounts}
        self.assertFalse(by_account[self.savings.id].over_allocated)
        self.assertTrue(by_account[self.checking.id].over_allocated)  # 1500 earmarked of 1000
        self.assertEqual(by_account[self.checking.id].unallocated, D("-500.00"))

    async def test_update_and_soft_delete(self):
        fund = await self._new_fund()
        updated = await funds.update_fund(
            fund.id, FundUpdate(name="Japan", target_date=self.today + timedelta(days=90)), self.db, self.user
        )
        self.assertEqual((updated.name, updated.target_amount), ("Japan", D("1200.00")))
        self.assertIsNotNone(updated.required_monthly)

        with self.assertRaises(HTTPException) as ctx:
            await funds.update_fund(fund.id, FundUpdate(account_id=uuid.uuid4()), self.db, self.user)
        self.assertEqual(ctx.exception.status_code, 404)

        await funds.delete_fund(fund.id, self.db, self.user)
        self.assertEqual((await funds.list_funds(self.db, self.user)).funds, [])
        row = await self.db.get(SinkingFund, fund.id)
        self.assertIsNotNone(row.deleted_at)
        with self.assertRaises(HTTPException):
            await funds.add_contribution(fund.id, ContributionCreate(amount=D("1")), self.db, self.user)

    async def test_safe_to_spend_uses_funds_and_bills_before_income(self):
        await self._new_fund(initial_allocation=D("400.00"))
        self.db.add_all([
            self._item("Rent", "700.00", 3),
            self._item("Pay", "2500.00", 5, RecurringType.income),
            self._item("Insurance", "90.00", 9),
        ])
        await self.db.commit()

        result = await cashflow.get_safe_to_spend(self.db, self.user)
        self.assertEqual(result.liquid_balance, 6000.0)
        self.assertEqual(result.fund_allocations, 400.0)
        self.assertEqual(result.upcoming_bills, 700.0)
        self.assertEqual(result.credit_card_due, 0.0)
        self.assertFalse(result.include_credit_cards)
        self.assertEqual(result.next_income_date, self.today + timedelta(days=5))
        self.assertEqual(result.amount, 4900.0)
        self.assertIn("Safe to spend =", result.formula)

    async def test_safe_to_spend_toggle_includes_credit_card_due(self):
        self.db.add_all([
            Account(
                name=f"Visa {self.suffix}",
                type=AccountType.credit_card,
                current_balance=D("-350.00"),
                initial_balance=D("-350.00"),
                is_active=True,
            ),
            Account(
                name=f"Closed Card {self.suffix}",
                type=AccountType.credit_card,
                current_balance=D("-999.00"),
                initial_balance=D("-999.00"),
                is_active=False,
            ),
            Account(
                name=f"Credit Balance Card {self.suffix}",
                type=AccountType.credit_card,
                current_balance=D("40.00"),
                initial_balance=D("40.00"),
                is_active=True,
            ),
        ])
        await self.db.commit()

        without_cards = await cashflow.get_safe_to_spend(self.db, self.user, include_credit_cards=False)
        self.assertFalse(without_cards.include_credit_cards)
        self.assertEqual(without_cards.credit_card_due, 350.0)
        self.assertEqual(without_cards.amount, 6000.0)
        self.assertNotIn("credit cards", without_cards.formula)

        with_cards = await cashflow.get_safe_to_spend(self.db, self.user, include_credit_cards=True)
        self.assertTrue(with_cards.include_credit_cards)
        self.assertEqual(with_cards.credit_card_due, 350.0)
        self.assertEqual(with_cards.amount, 5650.0)
        self.assertIn("credit cards", with_cards.formula)

    # ── Calendar and low-balance alert ───────────────────────────────────────

    async def test_calendar_projects_each_account_and_flags_low_days(self):
        await cashflow.set_low_balance_threshold(
            self.checking.id, ThresholdIn(threshold=D("500.00")), self.db, self.user
        )
        self.db.add_all([
            self._item("Rent", "700.00", 3),
            self._item("Pay", "2500.00", 5, RecurringType.income),
        ])
        await self.db.commit()

        cal = await cashflow.cash_flow_calendar(days=30, db=self.db, current_user=self.user)
        self.assertEqual(len(cal.days), 30)
        self.assertEqual(cal.start_balance, 6000.0)
        chk = str(self.checking.id)
        self.assertEqual(cal.days[2].accounts[chk].balance, 1000.0)
        self.assertEqual(cal.days[3].accounts[chk].balance, 300.0)
        self.assertTrue(cal.days[3].is_low)
        self.assertEqual(cal.days[3].outflow, 700.0)
        self.assertEqual(cal.days[5].accounts[chk].balance, 2800.0)
        self.assertFalse(cal.days[5].is_low)
        account = next(a for a in cal.accounts if a.id == chk)
        self.assertEqual(account.first_low_date, self.today + timedelta(days=3))
        self.assertEqual(account.low_balance_threshold, 500.0)
        self.assertEqual((cal.min_balance, cal.min_balance_date), (5300.0, self.today + timedelta(days=3)))

        cleared = await cashflow.set_low_balance_threshold(self.checking.id, ThresholdIn(), self.db, self.user)
        self.assertIsNone(cleared.threshold)

    async def _run_alerts(self):
        sent = []

        def fake_send(sub, payload, vapid, subject):
            sent.append(payload)

        with patch.object(push_service, "_send_one", side_effect=fake_send):
            await alert_service.send_pending_alerts(self.db, self.today)
        return sent

    async def _subscribe(self):
        self.db.add(PushSubscription(
            user_id=self.user.id, endpoint=f"https://fcm.googleapis.com/fcm/send/{self.suffix}",
            p256dh="key", auth="auth",
        ))
        await self.db.commit()

    async def test_low_balance_warning_is_pushed_once_per_occurrence(self):
        await self._subscribe()
        self.checking.low_balance_threshold = D("500.00")
        # Far enough out that the bill itself does not raise a "due" alert.
        self.db.add(self._item("Rent", "700.00", 6))
        await self.db.commit()

        first = await self._run_alerts()
        second = await self._run_alerts()

        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertIn("projected to drop below $500.00", str(first[0]))
        key = await self.db.scalar(select(NotificationLog.key).where(NotificationLog.user_id == self.user.id))
        self.assertEqual(key, f"lowbal:{self.checking.id}:{(self.today + timedelta(days=6)).isoformat()}")

    async def test_low_balance_warning_respects_the_user_toggle_and_threshold(self):
        await self._subscribe()
        self.db.add(self._item("Rent", "700.00", 6))
        await self.db.commit()
        self.assertEqual(await self._run_alerts(), [])  # no threshold set

        self.checking.low_balance_threshold = D("500.00")
        self.user.push_low_balance = False
        await self.db.commit()
        self.assertEqual(await self._run_alerts(), [])

        self.user.push_low_balance = True
        await self.db.commit()
        self.assertEqual(len(await self._run_alerts()), 1)

    async def test_account_already_below_threshold_is_not_re_announced(self):
        await self._subscribe()
        self.checking.low_balance_threshold = D("2000.00")
        self.db.add(self._item("Rent", "700.00", 6))
        await self.db.commit()
        self.assertEqual(await self._run_alerts(), [])

    # ── Scenarios ────────────────────────────────────────────────────────────

    async def test_scenarios_are_saved_and_projected_without_touching_real_data(self):
        mortgage = Account(
            name=f"Mortgage {self.suffix}", type=AccountType.mortgage,
            current_balance=D("-200000.00"), initial_balance=D("-200000.00"), is_active=True,
        )
        rent = self._item("Rent", "700.00", 3)
        self.db.add_all([mortgage, rent])
        await self.db.flush()
        self.db.add(MortgageDetail(
            account_id=mortgage.id, original_principal=D("250000.00"), interest_rate=D("6.5"),
            term_months=360, start_date=self.today - timedelta(days=800),
        ))
        await self.db.commit()

        adjustments = [
            {"type": "extra_loan_payment", "loan_account_id": str(mortgage.id), "amount": "300",
             "frequency": "monthly", "start_date": self.today.isoformat(), "source_account_id": str(self.checking.id)},
            {"type": "one_off", "name": "Roof", "account_id": str(self.savings.id), "amount": "2000",
             "date": (self.today + timedelta(days=20)).isoformat()},
            {"type": "remove_recurring", "recurring_item_id": str(rent.id)},
        ]
        saved = await scenarios.create_scenario(
            ScenarioCreate(name=" Pay it down ", adjustments=adjustments), self.db, self.user
        )
        self.assertEqual(saved.name, "Pay it down")
        listed = await scenarios.list_scenarios(self.db, self.user)
        self.assertEqual([s.id for s in listed if s.id == saved.id], [saved.id])
        stored = await self.db.get(Scenario, saved.id)
        self.assertEqual(stored.adjustments[0]["type"], "extra_loan_payment")

        body = ProjectIn(adjustments=adjustments, months=12)
        result = await scenarios.project(body, self.db, self.user)
        self.assertEqual(len(result.points), 13)
        self.assertGreater(result.loans[0].interest_saved, 0)
        self.assertGreater(result.loans[0].months_saved, 0)
        # 12 extras (one per loan payment in the horizon) and the roof leave;
        # 12 rents (today+3 onward) stay.
        self.assertEqual(result.summary.liquid_delta, -12 * 300.0 - 2000.0 + 12 * 700.0)

        baseline = await scenarios.project(ProjectIn(months=12), self.db, self.user)
        self.assertEqual(baseline.summary.liquid_delta, 0.0)
        self.assertEqual(baseline.summary.liquid_baseline, result.summary.liquid_baseline)

        for account, expected in ((self.checking, "1000.00"), (self.savings, "5000.00"), (mortgage, "-200000.00")):
            await self.db.refresh(account)
            self.assertEqual(account.current_balance, D(expected))
        await self.db.refresh(rent)
        self.assertTrue(rent.is_active)
        self.assertEqual(rent.next_due_date, self.today + timedelta(days=3))

        renamed = await scenarios.update_scenario(
            saved.id, ScenarioUpdate(name="Aggressive", adjustments=[]), self.db, self.user
        )
        self.assertEqual((renamed.name, renamed.adjustments), ("Aggressive", []))
        await scenarios.delete_scenario(saved.id, self.db, self.user)
        with self.assertRaises(HTTPException):
            await scenarios.update_scenario(saved.id, ScenarioUpdate(name="x"), self.db, self.user)

    async def test_fund_contributions_cascade_with_the_fund_row(self):
        fund = await self._new_fund(initial_allocation=D("10.00"))
        await self.db.execute(delete(SinkingFund).where(SinkingFund.id == fund.id))
        await self.db.commit()
        left = await self.db.scalar(
            select(func.count()).select_from(FundContribution).where(FundContribution.fund_id == fund.id)
        )
        self.assertEqual(left, 0)

    async def test_scenario_projection_can_include_extras_and_budgets(self):
        rent_cat = Category(name=f"Rent {self.suffix}", type=CategoryType.expense)
        food_cat = Category(name=f"Food {self.suffix}", type=CategoryType.expense)
        self.db.add_all([rent_cat, food_cat])
        await self.db.commit()

        month_start = first_of_month(self.today)
        self.db.add_all([
            RecurringItem(
                name=f"Rent {self.suffix}",
                account_id=self.checking.id,
                category_id=rent_cat.id,
                created_by=self.user.id,
                amount=D("1000.00"),
                type=RecurringType.bill,
                frequency=RecurringFrequency.monthly,
                next_due_date=self.today + timedelta(days=5),
            ),
            ExtraExpense(
                name=f"Gas {self.suffix}",
                amount=D("100.00"),
                frequency=ExtraExpenseFrequency.monthly,
                is_active=True,
                created_by=self.user.id,
            ),
            Budget(category_id=rent_cat.id, month=month_start, amount=D("1000.00")),
            Budget(category_id=food_cat.id, month=month_start, amount=D("400.00")),
        ])
        await self.db.commit()

        base_only = await scenarios.project(ProjectIn(months=12), self.db, self.user)
        with_all = await scenarios.project(
            ProjectIn(
                months=12,
                include_extra_expenses=True,
                include_budgets=True,
                exclude_overlapping_budgets=False,
            ),
            self.db,
            self.user,
        )
        without_overlaps = await scenarios.project(
            ProjectIn(
                months=12,
                include_extra_expenses=True,
                include_budgets=True,
                exclude_overlapping_budgets=True,
            ),
            self.db,
            self.user,
        )

        # 12 months * (100 extra + 1000 rent budget + 400 food budget)
        self.assertEqual(
            with_all.summary.liquid_baseline,
            base_only.summary.liquid_baseline - 12 * 1500.0,
        )
        # Overlap skipped: 12 months * (100 extra + 400 food budget)
        self.assertEqual(
            without_overlaps.summary.liquid_baseline,
            base_only.summary.liquid_baseline - 12 * 500.0,
        )


if __name__ == "__main__":
    unittest.main()
