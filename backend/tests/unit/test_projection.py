import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.services.projection import (
    Flow,
    ProjectionAccount,
    first_low_crossings,
    occurrences,
    project_daily,
)
from app.utils.app_date import parse_timezone

D = Decimal


def flow(first: date, frequency: str | None = "monthly", amount: str = "-100", **kwargs) -> Flow:
    defaults = dict(id="f", name="Flow", account_id="a", amount=D(amount), first_date=first, frequency=frequency)
    defaults.update(kwargs)
    return Flow(**defaults)


class OccurrenceTests(unittest.TestCase):
    def test_monthly_on_the_31st_clamps_to_month_end_without_drifting(self):
        dates = occurrences(flow(date(2027, 1, 31)), date(2027, 1, 1), date(2027, 5, 31))
        self.assertEqual(
            dates,
            [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30), date(2027, 5, 31)],
        )

    def test_monthly_on_the_31st_uses_feb_29_in_a_leap_year(self):
        dates = occurrences(flow(date(2028, 1, 31)), date(2028, 1, 1), date(2028, 3, 31))
        self.assertEqual(dates, [date(2028, 1, 31), date(2028, 2, 29), date(2028, 3, 31)])

    def test_annual_item_on_leap_day_falls_back_to_feb_28_then_returns(self):
        dates = occurrences(flow(date(2028, 2, 29), "annually"), date(2028, 1, 1), date(2032, 12, 31))
        self.assertEqual(
            dates,
            [date(2028, 2, 29), date(2029, 2, 28), date(2030, 2, 28), date(2031, 2, 28), date(2032, 2, 29)],
        )

    def test_day_of_month_wins_over_a_clamped_anchor(self):
        # Stored next due date was clamped to Feb 28, but the bill is "on the 31st".
        dates = occurrences(
            flow(date(2027, 2, 28), day_of_month=31), date(2027, 2, 1), date(2027, 4, 30)
        )
        self.assertEqual(dates, [date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)])

    def test_weekly_and_biweekly_step_by_exact_days(self):
        start, end = date(2026, 12, 28), date(2027, 1, 25)
        self.assertEqual(len(occurrences(flow(start, "weekly"), start, end)), 5)
        self.assertEqual(
            occurrences(flow(start, "biweekly"), start, end),
            [date(2026, 12, 28), date(2027, 1, 11), date(2027, 1, 25)],
        )

    def test_quarterly_and_semiannual_cross_the_year_end(self):
        self.assertEqual(
            occurrences(flow(date(2026, 11, 30), "quarterly"), date(2026, 11, 1), date(2027, 6, 30)),
            [date(2026, 11, 30), date(2027, 2, 28), date(2027, 5, 30)],
        )
        self.assertEqual(
            occurrences(flow(date(2026, 8, 31), "semiannually"), date(2026, 8, 1), date(2027, 8, 31)),
            [date(2026, 8, 31), date(2027, 2, 28), date(2027, 8, 31)],
        )

    def test_window_bounds_are_inclusive(self):
        f = flow(date(2027, 3, 10))
        self.assertEqual(occurrences(f, date(2027, 3, 10), date(2027, 3, 10)), [date(2027, 3, 10)])
        self.assertEqual(occurrences(f, date(2027, 3, 11), date(2027, 4, 9)), [date(2027, 3, 11)])
        self.assertEqual(occurrences(f, date(2027, 3, 1), date(2027, 3, 9)), [])
        self.assertEqual(occurrences(f, date(2027, 3, 9), date(2027, 3, 1)), [])

    def test_overdue_item_is_paid_once_on_the_start_date_then_resumes(self):
        start = date(2027, 3, 15)
        # 40 days overdue: two scheduled dates are already past, one payment is owed.
        f = flow(date(2027, 2, 3))
        self.assertEqual(
            occurrences(f, start, date(2027, 5, 31)),
            [start, date(2027, 4, 3), date(2027, 5, 3)],
        )

    def test_overdue_item_whose_next_date_is_today_is_not_doubled(self):
        start = date(2027, 3, 15)
        self.assertEqual(
            occurrences(flow(date(2027, 2, 15)), start, date(2027, 4, 30)),
            [start, date(2027, 4, 15)],
        )

    def test_hypothetical_flows_do_not_carry_overdue(self):
        start = date(2027, 3, 15)
        f = flow(date(2027, 2, 3), carry_overdue=False)
        self.assertEqual(occurrences(f, start, date(2027, 4, 30)), [date(2027, 4, 3)])
        past_one_off = flow(date(2027, 2, 3), None, carry_overdue=False)
        self.assertEqual(occurrences(past_one_off, start, date(2027, 4, 30)), [])

    def test_one_off_happens_once(self):
        f = flow(date(2027, 3, 20), None)
        self.assertEqual(occurrences(f, date(2027, 3, 15), date(2027, 6, 30)), [date(2027, 3, 20)])
        self.assertEqual(occurrences(f, date(2027, 3, 21), date(2027, 6, 30)), [date(2027, 3, 21)])

    def test_end_date_is_inclusive_and_stops_the_schedule(self):
        f = flow(date(2027, 1, 10), end_date=date(2027, 3, 10))
        self.assertEqual(
            occurrences(f, date(2027, 1, 1), date(2027, 12, 31)),
            [date(2027, 1, 10), date(2027, 2, 10), date(2027, 3, 10)],
        )
        ended = flow(date(2027, 1, 10), end_date=date(2027, 1, 9))
        self.assertEqual(occurrences(ended, date(2027, 2, 1), date(2027, 12, 31)), [])

    def test_unknown_frequency_is_rejected(self):
        with self.assertRaises(ValueError):
            occurrences(flow(date(2027, 1, 1), "fortnightly"), date(2027, 1, 1), date(2027, 2, 1))


class ProjectDailyTests(unittest.TestCase):
    def setUp(self):
        self.checking = ProjectionAccount("a", "Checking", D("1000.00"), D("200.00"))
        self.card = ProjectionAccount("c", "Card", D("-50.00"), None, in_total=False)

    def test_balances_roll_forward_across_the_year_end(self):
        flows = [
            flow(date(2026, 12, 31), amount="-300", id="rent", name="Rent"),
            flow(date(2027, 1, 1), amount="2000", id="pay", name="Pay", kind="income"),
            flow(date(2027, 1, 1), amount="-25", id="net", name="Netflix", account_id="c"),
        ]
        p = project_daily([self.checking, self.card], flows, date(2026, 12, 30), 4)

        self.assertEqual([d.date for d in p.days], [date(2026, 12, 30) + timedelta(days=i) for i in range(4)])
        self.assertEqual([d.balance for d in p.days], [D("1000.00"), D("700.00"), D("2700.00"), D("2700.00")])
        new_year = p.days[2]
        self.assertEqual((new_year.inflow, new_year.outflow), (D("2000"), D("0.00")))
        # The card moves on its own line and stays out of the liquid total.
        self.assertEqual(new_year.accounts["c"].balance, D("-75.00"))
        self.assertEqual(new_year.accounts["c"].outflow, D("25"))
        self.assertEqual([e.flow_id for e in new_year.events], ["pay", "net"])

    def test_same_day_events_net_out_and_are_all_listed(self):
        flows = [
            flow(date(2027, 1, 5), amount="-900", id="rent"),
            flow(date(2027, 1, 5), amount="500", id="pay"),
        ]
        day = project_daily([self.checking], flows, date(2027, 1, 5), 1).days[0]
        self.assertEqual((day.inflow, day.outflow, day.balance), (D("500"), D("900"), D("600.00")))
        self.assertEqual(len(day.events), 2)

    def test_flows_on_unknown_accounts_and_zero_amounts_are_ignored(self):
        flows = [
            flow(date(2027, 1, 5), account_id="deleted"),
            flow(date(2027, 1, 5), amount="0"),
        ]
        day = project_daily([self.checking], flows, date(2027, 1, 5), 1).days[0]
        self.assertEqual(day.balance, D("1000.00"))
        self.assertEqual(day.events, [])

    def test_at_least_one_day_is_required(self):
        with self.assertRaises(ValueError):
            project_daily([self.checking], [], date(2027, 1, 5), 0)

    def test_ninety_days_from_a_leap_january_has_ninety_days(self):
        p = project_daily([self.checking], [], date(2028, 1, 31), 90)
        self.assertEqual(len(p.days), 90)
        self.assertEqual(p.days[29].date, date(2028, 2, 29))
        self.assertEqual(p.days[-1].date, date(2028, 4, 29))

    def test_low_flag_is_strictly_below_the_threshold(self):
        flows = [flow(date(2027, 1, 5), None, "-800"), flow(date(2027, 1, 6), None, "-0.01")]
        p = project_daily([self.checking], flows, date(2027, 1, 5), 2)
        self.assertFalse(p.days[0].accounts["a"].is_low)  # exactly 200.00
        self.assertTrue(p.days[1].accounts["a"].is_low)
        self.assertTrue(p.days[1].is_low)


class LowCrossingTests(unittest.TestCase):
    def test_first_crossing_is_reported_with_its_date_and_balance(self):
        account = ProjectionAccount("a", "Checking", D("1000"), D("500"))
        flows = [flow(date(2027, 1, 10), None, "-600"), flow(date(2027, 1, 20), None, "-100")]
        crossings = first_low_crossings(project_daily([account], flows, date(2027, 1, 5), 30))
        self.assertEqual(len(crossings), 1)
        self.assertEqual((crossings[0].date, crossings[0].balance), (date(2027, 1, 10), D("400")))
        self.assertEqual(crossings[0].threshold, D("500"))

    def test_account_already_below_threshold_has_not_crossed(self):
        account = ProjectionAccount("a", "Checking", D("100"), D("500"))
        flows = [flow(date(2027, 1, 10), None, "-50")]
        self.assertEqual(first_low_crossings(project_daily([account], flows, date(2027, 1, 5), 30)), [])

    def test_recovery_and_second_drop_is_a_crossing(self):
        account = ProjectionAccount("a", "Checking", D("100"), D("500"))
        flows = [flow(date(2027, 1, 10), None, "1000"), flow(date(2027, 1, 20), None, "-900")]
        crossings = first_low_crossings(project_daily([account], flows, date(2027, 1, 5), 30))
        self.assertEqual([c.date for c in crossings], [date(2027, 1, 20)])

    def test_accounts_without_a_threshold_never_cross(self):
        account = ProjectionAccount("a", "Checking", D("100"), None)
        flows = [flow(date(2027, 1, 10), None, "-5000")]
        self.assertEqual(first_low_crossings(project_daily([account], flows, date(2027, 1, 5), 30)), [])

    def test_drop_on_the_first_day_counts_from_the_opening_balance(self):
        account = ProjectionAccount("a", "Checking", D("600"), D("500"))
        flows = [flow(date(2027, 1, 5), None, "-200")]
        crossings = first_low_crossings(project_daily([account], flows, date(2027, 1, 5), 5))
        self.assertEqual([c.date for c in crossings], [date(2027, 1, 5)])


class TimezoneBoundaryTests(unittest.TestCase):
    """The projection works in app-timezone calendar dates, never instants."""

    def test_the_same_instant_is_a_different_first_day_per_app_timezone(self):
        instant = datetime(2026, 12, 31, 11, 30, tzinfo=timezone.utc)
        auckland = instant.astimezone(parse_timezone("Pacific/Auckland")).date()
        honolulu = instant.astimezone(parse_timezone("Pacific/Honolulu")).date()
        self.assertEqual((auckland, honolulu), (date(2027, 1, 1), date(2026, 12, 31)))

        account = ProjectionAccount("a", "Checking", D("500"))
        rent = [flow(date(2027, 1, 1), amount="-400")]
        # In Auckland the rent is due today; in Honolulu it is still tomorrow.
        self.assertEqual(project_daily([account], rent, auckland, 2).days[0].balance, D("100"))
        in_honolulu = project_daily([account], rent, honolulu, 2)
        self.assertEqual([d.balance for d in in_honolulu.days], [D("500"), D("100")])

    def test_bill_due_yesterday_in_app_timezone_is_overdue_not_dropped(self):
        instant = datetime(2027, 3, 14, 10, 30, tzinfo=timezone.utc)
        today = instant.astimezone(parse_timezone("Asia/Tokyo")).date()
        self.assertEqual(today, date(2027, 3, 14))
        account = ProjectionAccount("a", "Checking", D("500"))
        p = project_daily([account], [flow(date(2027, 3, 13), amount="-400")], today, 1)
        self.assertEqual(p.days[0].balance, D("100"))


if __name__ == "__main__":
    unittest.main()
