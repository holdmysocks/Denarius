"""Regression tests for the planning/subscription review fixes."""

import unittest
import uuid
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy.dialects import postgresql

from app.models.recurring_item import RecurringFrequency, RecurringType
from app.services import subscription_service
from app.services.planning_data import flow_from_item
from app.services.planning_math import safe_to_spend
from app.services.projection import Flow, ProjectionAccount, occurrences, project_daily
from app.services.scenario_engine import apply_adjustments
from app.services.subscription_detection import SubscriptionCandidate
from app.utils.date_utils import advance_by_frequency

D = Decimal


def flow(first: date, frequency: str | None = "monthly", amount: str = "-100", **kwargs) -> Flow:
    defaults = dict(id="f", name="Flow", account_id="chk", amount=D(amount), first_date=first, frequency=frequency)
    defaults.update(kwargs)
    return Flow(**defaults)


def real_due_dates(first: date, frequency: RecurringFrequency, end: date) -> list[date]:
    """What next_due_date really does: one advance_by_frequency per payment."""
    out, d = [], first
    while d <= end:
        out.append(d)
        d = advance_by_frequency(d, frequency)
    return out


class ProjectionMatchesRealDueDatesTests(unittest.TestCase):
    def test_every_frequency_from_awkward_anchors(self):
        end = date(2031, 12, 31)
        for anchor in (date(2027, 1, 31), date(2027, 1, 30), date(2028, 2, 29), date(2027, 8, 31), date(2027, 3, 15)):
            for frequency in RecurringFrequency:
                with self.subTest(anchor=anchor, frequency=frequency.value):
                    self.assertEqual(
                        occurrences(flow(anchor, frequency.value), anchor, end),
                        real_due_dates(anchor, frequency, end),
                    )

    def test_item_due_jan_31_is_projected_on_mar_28_not_mar_31(self):
        dates = occurrences(flow(date(2027, 1, 31)), date(2027, 1, 1), date(2027, 3, 31))
        self.assertEqual(dates, [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 28)])

    def test_stale_day_of_month_on_the_item_is_ignored(self):
        item = SimpleNamespace(
            id=uuid.uuid4(), name="Rent", account_id=uuid.uuid4(), amount=D("900"),
            type=RecurringType.bill, frequency=RecurringFrequency.monthly,
            next_due_date=date(2027, 1, 15), day_of_month=1, auto_post=False,
        )
        f = flow_from_item(item)
        self.assertEqual(
            occurrences(f, date(2027, 1, 1), date(2027, 3, 31)),
            [date(2027, 1, 15), date(2027, 2, 15), date(2027, 3, 15)],
        )
        self.assertFalse(f.auto_post)

    def test_unknown_frequency_is_rejected(self):
        with self.assertRaises(ValueError):
            occurrences(flow(date(2027, 1, 1), "fortnightly"), date(2027, 1, 1), date(2027, 2, 1))


class AutoPostCatchUpTests(unittest.TestCase):
    start = date(2027, 3, 15)

    def test_each_missed_period_is_projected_one_per_daily_run(self):
        # Due Jan 3, Feb 3, Mar 3 were all missed: the job posts one per run.
        f = flow(date(2027, 1, 3), auto_post=True)
        self.assertEqual(
            occurrences(f, self.start, date(2027, 5, 31)),
            [self.start, self.start + timedelta(days=1), self.start + timedelta(days=2),
             date(2027, 4, 3), date(2027, 5, 3)],
        )

    def test_same_item_without_auto_post_is_owed_once(self):
        f = flow(date(2027, 1, 3))
        self.assertEqual(
            occurrences(f, self.start, date(2027, 5, 31)), [self.start, date(2027, 4, 3), date(2027, 5, 3)]
        )

    def test_missed_period_and_one_due_today_post_on_consecutive_days(self):
        f = flow(date(2027, 2, 15), auto_post=True)
        self.assertEqual(
            occurrences(f, self.start, date(2027, 4, 30)),
            [self.start, self.start + timedelta(days=1), date(2027, 4, 15)],
        )

    def test_catch_up_is_cut_off_by_the_window_and_the_end_date(self):
        f = flow(date(2027, 1, 3), auto_post=True)
        self.assertEqual(occurrences(f, self.start, self.start), [self.start])
        ended = flow(date(2027, 1, 3), auto_post=True, end_date=date(2027, 2, 10))
        self.assertEqual(
            occurrences(ended, self.start, date(2027, 5, 31)), [self.start, self.start + timedelta(days=1)]
        )

    def test_on_time_auto_post_item_is_unchanged(self):
        f = flow(date(2027, 3, 20), auto_post=True)
        self.assertEqual(occurrences(f, self.start, date(2027, 4, 30)), [date(2027, 3, 20), date(2027, 4, 20)])

    def test_weekly_backlog_drains_until_the_schedule_catches_up(self):
        # Weekly dues Mar 1, 8, 15 are owed on Mar 15, 16, 17; Mar 22 is on time.
        f = flow(date(2027, 3, 1), "weekly", auto_post=True)
        self.assertEqual(
            occurrences(f, self.start, date(2027, 3, 22)),
            [date(2027, 3, 15), date(2027, 3, 16), date(2027, 3, 17), date(2027, 3, 22)],
        )

    def test_balance_reflects_every_missed_period(self):
        accounts = [ProjectionAccount("chk", "Checking", D("1000"))]
        projection = project_daily(accounts, [flow(date(2027, 1, 3), auto_post=True)], self.start, 3)
        self.assertEqual([d.balance for d in projection.days], [D("900"), D("800"), D("700")])


class SafeToSpendWindowTests(unittest.TestCase):
    today = date(2027, 3, 10)

    def setUp(self):
        self.accounts = [
            ProjectionAccount("chk", "Checking", D("2000.00")),
            ProjectionAccount("sav", "Savings", D("5000.00")),
        ]

    def test_income_due_today_uses_the_following_income_as_window_end(self):
        flows = [
            flow(self.today, "biweekly", "1500", id="pay", name="Pay", kind="income"),
            flow(self.today, None, "-80", id="power", name="Power"),            # due today
            flow(date(2027, 3, 11), "monthly", "-1200", id="rent", name="Rent"),  # tomorrow
            flow(date(2027, 3, 24), "monthly", "-60", id="phone", name="Phone"),  # on next payday
            flow(date(2027, 3, 25), "monthly", "-400", id="ins", name="Insurance"),  # after it
        ]
        result = safe_to_spend(self.accounts, flows, [], self.today)
        self.assertEqual(result.next_income_date, date(2027, 3, 24))
        self.assertEqual(result.window_end, date(2027, 3, 24))
        self.assertEqual([b.name for b in result.bills], ["Power", "Rent", "Phone"])
        self.assertEqual(result.upcoming_bills, D("1340"))
        self.assertEqual(result.amount, D("7000.00") - D("1340"))

    def test_overdue_income_with_no_other_inside_the_window_falls_back_to_thirty_days(self):
        flows = [
            flow(date(2027, 2, 1), "quarterly", "4000", id="pay", name="Pay", kind="income"),
            flow(date(2027, 3, 11), "monthly", "-1200", id="rent", name="Rent"),
        ]
        result = safe_to_spend(self.accounts, flows, [], self.today)
        self.assertIsNone(result.next_income_date)
        self.assertEqual(result.window_end, date(2027, 4, 9))
        self.assertEqual(result.upcoming_bills, D("1200"))

    def test_another_income_stream_after_today_closes_the_window(self):
        flows = [
            flow(date(2027, 3, 1), "monthly", "3000", id="pay", name="Pay", kind="income"),      # overdue
            flow(date(2027, 3, 18), "monthly", "900", id="side", name="Side", kind="income"),
            flow(date(2027, 3, 12), "monthly", "-200", id="a", name="A"),
            flow(date(2027, 3, 20), "monthly", "-300", id="b", name="B"),
        ]
        result = safe_to_spend(self.accounts, flows, [], self.today)
        self.assertEqual(result.window_end, date(2027, 3, 18))
        self.assertEqual(result.upcoming_bills, D("200"))


class FundAllocationCapTests(unittest.TestCase):
    today = date(2027, 3, 10)

    def test_over_allocated_account_cannot_take_from_another(self):
        accounts = [
            ProjectionAccount("chk", "Checking", D("2000.00")),
            ProjectionAccount("sav", "Savings", D("200.00")),
        ]
        result = safe_to_spend(accounts, [], [("sav", D("600")), ("sav", D("400"))], self.today)
        self.assertEqual(result.fund_allocations, D("200.00"))
        self.assertEqual(result.amount, D("2000.00"))

    def test_cap_is_per_account_and_leaves_covered_funds_alone(self):
        accounts = [
            ProjectionAccount("chk", "Checking", D("2000.00")),
            ProjectionAccount("sav", "Savings", D("200.00")),
        ]
        funds = [("sav", D("1000")), ("chk", D("500"))]
        result = safe_to_spend(accounts, [], funds, self.today)
        self.assertEqual(result.fund_allocations, D("700.00"))
        self.assertEqual(result.amount, D("1500.00"))

    def test_overdrawn_account_earmarks_nothing(self):
        accounts = [
            ProjectionAccount("chk", "Checking", D("-50.00")),
            ProjectionAccount("sav", "Savings", D("300.00")),
        ]
        result = safe_to_spend(accounts, [], [("chk", D("100"))], self.today)
        self.assertEqual(result.fund_allocations, D("0.00"))
        self.assertEqual(result.amount, D("250.00"))


def pay() -> Flow:
    return Flow("pay", "Pay", "chk", D("3000"), date(2027, 1, 15), "monthly", "income")


def rent() -> Flow:
    return Flow("rent", "Rent", "chk", D("-1000"), date(2027, 1, 20), "monthly", "bill")


class StackedAdjustmentTests(unittest.TestCase):
    today = date(2027, 1, 10)
    end = date(2027, 7, 31)

    def _amounts(self, flows: list[Flow], prefix: str) -> list[tuple[date, Decimal]]:
        return sorted(
            (d, f.amount) for f in flows if f.id.startswith(prefix) for d in occurrences(f, self.today, self.end)
        )

    def _change(self, amount: str, start: date, item: str = "pay") -> dict:
        return {"type": "income_change", "recurring_item_id": item, "new_amount": D(amount), "start_date": start}

    def test_two_income_changes_on_one_item_both_apply(self):
        adj = [self._change("3500", date(2027, 3, 1)), self._change("4000", date(2027, 6, 1))]
        expected = [
            (date(2027, 1, 15), D("3000")), (date(2027, 2, 15), D("3000")),
            (date(2027, 3, 15), D("3500")), (date(2027, 4, 15), D("3500")), (date(2027, 5, 15), D("3500")),
            (date(2027, 6, 15), D("4000")), (date(2027, 7, 15), D("4000")),
        ]
        flows, _ = apply_adjustments([pay(), rent()], adj, self.today)
        self.assertEqual(self._amounts(flows, "pay"), expected)
        # Listed the other way round, the result is the same: date order decides.
        flows, _ = apply_adjustments([pay(), rent()], adj[::-1], self.today)
        self.assertEqual(self._amounts(flows, "pay"), expected)
        self.assertEqual(len(self._amounts(flows, "rent")), 7)

    def test_income_change_then_later_removal(self):
        adj = [
            {"type": "remove_recurring", "recurring_item_id": "pay", "start_date": date(2027, 5, 1)},
            self._change("3500", date(2027, 3, 1)),
        ]
        flows, _ = apply_adjustments([pay()], adj, self.today)
        self.assertEqual(
            self._amounts(flows, "pay"),
            [(date(2027, 1, 15), D("3000")), (date(2027, 2, 15), D("3000")),
             (date(2027, 3, 15), D("3500")), (date(2027, 4, 15), D("3500"))],
        )

    def test_removed_item_stays_removed(self):
        adj = [
            {"type": "remove_recurring", "recurring_item_id": "pay", "start_date": date(2027, 3, 1)},
            self._change("9999", date(2027, 5, 1)),
        ]
        flows, _ = apply_adjustments([pay()], adj, self.today)
        self.assertEqual(self._amounts(flows, "pay"), [(date(2027, 1, 15), D("3000")), (date(2027, 2, 15), D("3000"))])

    def test_change_to_zero_then_back_keeps_the_direction(self):
        adj = [self._change("0", date(2027, 2, 1), "rent"), self._change("1200", date(2027, 4, 1), "rent")]
        flows, _ = apply_adjustments([rent()], adj, self.today)
        amounts = dict(self._amounts(flows, "rent"))
        self.assertEqual(amounts[date(2027, 1, 20)], D("-1000"))
        self.assertEqual(amounts[date(2027, 3, 20)], D("0"))
        self.assertEqual(amounts[date(2027, 4, 20)], D("-1200"))

    def test_same_date_changes_last_in_list_wins(self):
        adj = [self._change("3500", date(2027, 3, 1)), self._change("3600", date(2027, 3, 1))]
        flows, _ = apply_adjustments([pay()], adj, self.today)
        self.assertEqual(dict(self._amounts(flows, "pay"))[date(2027, 3, 15)], D("3600"))


class _RecordingSession:
    def __init__(self):
        self.statements = []

    async def execute(self, statement, *args, **kwargs):
        self.statements.append(statement)


class AcceptedSuggestionTests(unittest.IsolatedAsyncioTestCase):
    async def test_history_is_not_linked_so_deleting_it_cannot_rewind_the_due_date(self):
        item = SimpleNamespace(
            id=uuid.uuid4(), created_by=uuid.uuid4(), next_due_date=date(2027, 4, 5),
            last_paid_date=None, last_paid_amount=None, last_paid_transaction_id=uuid.uuid4(),
        )
        candidate = SubscriptionCandidate(
            key="netflix|monthly", name="Netflix", frequency=RecurringFrequency.monthly,
            typical_amount=D("15.99"), last_amount=D("15.99"), last_date=date(2027, 3, 5),
            next_expected_date=date(2027, 4, 5), occurrences=3,
            monthly_cost=D("15.99"), yearly_cost=D("191.88"),
            transaction_ids=(uuid.uuid4(), uuid.uuid4(), uuid.uuid4()),
        )
        db = _RecordingSession()
        await subscription_service.record_accepted(db, item, candidate)

        sql = [str(s.compile(dialect=postgresql.dialect())) for s in db.statements]
        # detach_recurring only rewinds for transactions carrying recurring_item_id,
        # so the fix holds as long as no transaction row is ever written here.
        self.assertFalse(any("transactions" in s for s in sql), sql)
        self.assertEqual(len(sql), 2)
        self.assertTrue(sql[0].startswith("UPDATE subscription_dismissals"))
        self.assertTrue(sql[1].startswith("INSERT INTO subscription_dismissals"))
        self.assertIn("ON CONFLICT", sql[1])
        params = db.statements[1].compile(dialect=postgresql.dialect()).params
        self.assertEqual(params["key"], "netflix|monthly")
        self.assertEqual(params["recurring_item_id"], item.id)

        self.assertEqual(item.next_due_date, date(2027, 4, 5))
        self.assertEqual(item.last_paid_date, date(2027, 3, 5))
        self.assertEqual(item.last_paid_amount, D("15.99"))
        self.assertIsNone(item.last_paid_transaction_id)

    def test_module_no_longer_offers_history_linking(self):
        self.assertFalse(hasattr(subscription_service, "link_history"))


if __name__ == "__main__":
    unittest.main()
