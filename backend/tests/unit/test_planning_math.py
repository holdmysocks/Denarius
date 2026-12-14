import unittest
from datetime import date
from decimal import Decimal

from app.services.planning_math import (
    contributions_left,
    expected_allocation,
    fund_status,
    required_monthly_contribution,
    safe_to_spend,
)
from app.services.projection import Flow, ProjectionAccount

D = Decimal


class RequiredContributionTests(unittest.TestCase):
    def test_counts_the_current_month_but_not_the_target_month(self):
        # Dec, Jan, Feb -> three contributions before a 1 March target.
        self.assertEqual(contributions_left(date(2026, 12, 9), date(2027, 3, 1)), 3)
        self.assertEqual(contributions_left(date(2026, 12, 9), date(2027, 3, 31)), 3)

    def test_target_in_the_current_month_or_past_leaves_one(self):
        self.assertEqual(contributions_left(date(2026, 12, 9), date(2026, 12, 31)), 1)
        self.assertEqual(contributions_left(date(2026, 12, 9), date(2026, 12, 9)), 1)
        self.assertEqual(contributions_left(date(2026, 12, 9), date(2026, 6, 1)), 1)

    def test_month_ends_and_leap_day(self):
        self.assertEqual(contributions_left(date(2028, 1, 31), date(2028, 2, 29)), 1)
        self.assertEqual(contributions_left(date(2027, 2, 28), date(2028, 2, 29)), 12)
        self.assertEqual(contributions_left(date(2026, 12, 31), date(2027, 1, 1)), 1)

    def test_required_amount_rounds_up_so_the_target_is_reached(self):
        required = required_monthly_contribution(D("1000"), D("0"), date(2026, 12, 9), date(2027, 3, 1))
        self.assertEqual(required, D("333.34"))
        self.assertGreaterEqual(required * 3, D("1000"))

    def test_existing_allocation_reduces_the_requirement(self):
        self.assertEqual(
            required_monthly_contribution(D("1200"), D("600"), date(2027, 1, 15), date(2027, 7, 1)),
            D("100.00"),
        )

    def test_no_target_date_means_no_requirement(self):
        self.assertIsNone(required_monthly_contribution(D("1000"), D("0"), date(2026, 12, 9), None))

    def test_fully_funded_or_overfunded_needs_nothing(self):
        for allocated in ("1000", "1500"):
            self.assertEqual(
                required_monthly_contribution(D("1000"), D(allocated), date(2026, 12, 9), date(2027, 3, 1)),
                D("0.00"),
            )

    def test_past_target_requires_everything_now(self):
        self.assertEqual(
            required_monthly_contribution(D("1000"), D("250"), date(2026, 12, 9), date(2026, 11, 1)),
            D("750.00"),
        )


class FundStatusTests(unittest.TestCase):
    start, target = date(2027, 1, 1), date(2027, 12, 31)

    def test_expected_allocation_is_linear_in_days(self):
        # 364 days in total; 91 elapsed on 2 April.
        self.assertEqual(expected_allocation(D("3640"), self.start, self.target, date(2027, 4, 2)), D("910.00"))
        self.assertEqual(expected_allocation(D("3640"), self.start, self.target, self.start), D("0.00"))
        self.assertEqual(expected_allocation(D("3640"), self.start, self.target, self.target), D("3640"))

    def test_expected_allocation_spans_a_leap_day(self):
        # 1 Jan 2028 -> 1 Jan 2029 is 366 days.
        self.assertEqual(
            expected_allocation(D("366"), date(2028, 1, 1), date(2029, 1, 1), date(2028, 3, 1)), D("60.00")
        )

    def test_target_on_or_before_start_expects_everything(self):
        self.assertEqual(expected_allocation(D("500"), self.start, self.start, self.start), D("500"))

    def test_today_before_start_expects_nothing(self):
        self.assertEqual(expected_allocation(D("500"), self.start, self.target, date(2026, 12, 1)), D("0.00"))

    def test_statuses(self):
        mid = date(2027, 4, 2)  # 910 expected of 3640
        cases = [
            (D("3640"), self.target, mid, "complete"),
            (D("4000"), self.target, mid, "complete"),
            (D("100"), None, mid, "no_deadline"),
            (D("910"), self.target, mid, "on_track"),
            (D("909.99"), self.target, mid, "behind"),
            (D("0"), self.target, self.start, "on_track"),
            (D("3000"), self.target, date(2028, 1, 1), "overdue"),
            # On the target day itself it is not yet overdue, but must be full.
            (D("3000"), self.target, self.target, "behind"),
        ]
        for allocated, target, today, expected in cases:
            with self.subTest(allocated=allocated, today=today):
                self.assertEqual(fund_status(D("3640"), allocated, self.start, target, today), expected)


def flow(name: str, amount: str, first: date, frequency: str | None = "monthly", account: str = "chk", kind: str = "bill") -> Flow:
    return Flow(id=name, name=name, account_id=account, amount=D(amount), first_date=first, frequency=frequency, kind=kind)


class SafeToSpendTests(unittest.TestCase):
    today = date(2027, 3, 10)

    def setUp(self):
        self.accounts = [
            ProjectionAccount("chk", "Checking", D("2000.00")),
            ProjectionAccount("sav", "Savings", D("5000.00")),
        ]

    def test_formula_liquid_minus_funds_minus_bills_before_next_income(self):
        flows = [
            flow("Pay", "3000", date(2027, 3, 25), kind="income"),
            flow("Rent", "-1200", date(2027, 3, 15)),
            flow("Phone", "-60", date(2027, 3, 20), kind="subscription"),
            flow("Insurance", "-400", date(2027, 3, 28)),  # after payday
        ]
        funds = [("sav", D("1500.00")), ("chk", D("250.00"))]
        result = safe_to_spend(self.accounts, flows, funds, self.today)

        self.assertEqual(result.liquid_balance, D("7000.00"))
        self.assertEqual(result.fund_allocations, D("1750.00"))
        self.assertEqual(result.upcoming_bills, D("1260"))
        self.assertEqual(result.next_income_date, date(2027, 3, 25))
        self.assertEqual(result.window_end, date(2027, 3, 25))
        self.assertEqual(result.amount, D("7000.00") - D("1750.00") - D("1260"))
        self.assertEqual([b.name for b in result.bills], ["Rent", "Phone"])

    def test_bill_due_on_the_income_day_is_counted(self):
        flows = [
            flow("Pay", "3000", date(2027, 3, 25), kind="income"),
            flow("Rent", "-1200", date(2027, 3, 25)),
            flow("Gym", "-40", date(2027, 3, 26)),
        ]
        result = safe_to_spend(self.accounts, flows, [], self.today)
        self.assertEqual(result.upcoming_bills, D("1200"))

    def test_overdue_bill_counts_once_as_due_today(self):
        flows = [
            flow("Pay", "3000", date(2027, 3, 12), kind="income"),
            flow("Power", "-90", date(2027, 1, 5)),  # two cycles overdue
        ]
        result = safe_to_spend(self.accounts, flows, [], self.today)
        self.assertEqual(result.upcoming_bills, D("90"))
        self.assertEqual(result.bills[0].date, self.today)

    def test_weekly_bill_is_counted_for_every_occurrence_before_income(self):
        flows = [
            flow("Pay", "3000", date(2027, 3, 31), kind="income"),
            flow("Cleaner", "-50", date(2027, 3, 10), "weekly"),  # 10, 17, 24, 31
        ]
        self.assertEqual(safe_to_spend(self.accounts, flows, [], self.today).upcoming_bills, D("200"))

    def test_without_income_the_window_is_thirty_days(self):
        flows = [
            flow("Rent", "-1200", date(2027, 4, 9)),   # day 30: inside
            flow("Tax", "-999", date(2027, 4, 10), None),  # day 31: outside
        ]
        result = safe_to_spend(self.accounts, flows, [], self.today)
        self.assertIsNone(result.next_income_date)
        self.assertEqual(result.window_end, date(2027, 4, 9))
        self.assertEqual(result.upcoming_bills, D("1200"))

    def test_income_beyond_the_window_does_not_extend_it(self):
        flows = [
            flow("Bonus", "9000", date(2027, 9, 1), "annually", kind="income"),
            flow("Rent", "-1200", date(2027, 4, 1)),
        ]
        result = safe_to_spend(self.accounts, flows, [], self.today)
        self.assertIsNone(result.next_income_date)
        self.assertEqual(result.upcoming_bills, D("1200"))

    def test_overdue_income_does_not_close_the_window(self):
        # Pay is overdue (not received yet): the window runs to the pay after it.
        flows = [
            flow("Pay", "3000", date(2027, 3, 8), kind="income"),
            flow("Rent", "-1200", date(2027, 3, 10)),
            flow("Gym", "-40", date(2027, 3, 11)),
        ]
        result = safe_to_spend(self.accounts, flows, [], self.today)
        self.assertEqual(result.next_income_date, date(2027, 4, 8))
        self.assertEqual(result.window_end, date(2027, 4, 8))
        self.assertEqual(result.upcoming_bills, D("1240"))

    def test_only_liquid_accounts_and_their_funds_count(self):
        flows = [
            flow("Pay", "3000", date(2027, 3, 12), account="brokerage", kind="income"),
            flow("Card fee", "-99", date(2027, 3, 11), account="card"),
            flow("Rent", "-1200", date(2027, 3, 15)),
        ]
        funds = [("brokerage", D("10000")), ("sav", D("500"))]
        result = safe_to_spend(self.accounts, flows, funds, self.today)
        self.assertIsNone(result.next_income_date)  # income lands outside liquid accounts
        self.assertEqual(result.fund_allocations, D("500"))
        self.assertEqual(result.upcoming_bills, D("1200"))
        self.assertEqual(result.amount, D("5300.00"))

    def test_result_can_be_negative(self):
        accounts = [ProjectionAccount("chk", "Checking", D("300.00"))]
        flows = [flow("Rent", "-1200", date(2027, 3, 15))]
        result = safe_to_spend(accounts, flows, [("chk", D("200"))], self.today)
        self.assertEqual(result.amount, D("-1100.00"))

    def test_nothing_scheduled_is_just_the_unearmarked_balance(self):
        result = safe_to_spend(self.accounts, [], [("chk", D("100"))], self.today)
        self.assertEqual(result.amount, D("6900.00"))
        self.assertEqual(result.bills, [])

    def test_month_end_window_over_a_leap_february(self):
        today = date(2028, 2, 1)
        flows = [
            flow("Pay", "3000", date(2028, 2, 29), kind="income"),
            flow("Rent", "-1200", date(2028, 1, 31)),  # overdue -> today; next is 29 Feb
        ]
        result = safe_to_spend(self.accounts, flows, [], today)
        self.assertEqual(result.window_end, date(2028, 2, 29))
        self.assertEqual([b.date for b in result.bills], [today, date(2028, 2, 29)])
        self.assertEqual(result.upcoming_bills, D("2400"))

    def test_credit_cards_excluded_by_default_still_report_due_amount(self):
        cards = [
            ProjectionAccount("cc1", "Visa", D("-450.25")),
            ProjectionAccount("cc2", "Mastercard", D("-100.00")),
        ]
        result = safe_to_spend(
            self.accounts, [], [], self.today, credit_card_accounts=cards
        )
        self.assertFalse(result.include_credit_cards)
        self.assertEqual(result.credit_card_due, D("550.25"))
        self.assertEqual(result.amount, D("7000.00"))

    def test_include_credit_cards_deducts_owed_balances(self):
        cards = [
            ProjectionAccount("cc1", "Visa", D("-450.25")),
            ProjectionAccount("cc2", "Mastercard", D("-100.00")),
        ]
        flows = [flow("Rent", "-1200", date(2027, 3, 15))]
        result = safe_to_spend(
            self.accounts,
            flows,
            [("chk", D("250.00"))],
            self.today,
            credit_card_accounts=cards,
            include_credit_cards=True,
        )
        self.assertTrue(result.include_credit_cards)
        self.assertEqual(result.credit_card_due, D("550.25"))
        self.assertEqual(result.amount, D("7000.00") - D("250.00") - D("1200") - D("550.25"))

    def test_positive_or_zero_credit_card_balance_does_not_inflate_safe_to_spend(self):
        cards = [
            ProjectionAccount("cc1", "Visa", D("-200.00")),
            ProjectionAccount("cc2", "Amex", D("75.00")),  # overpaid/credit balance
            ProjectionAccount("cc3", "Discover", D("0.00")),
        ]
        result = safe_to_spend(
            self.accounts,
            [],
            [],
            self.today,
            credit_card_accounts=cards,
            include_credit_cards=True,
        )
        self.assertEqual(result.credit_card_due, D("200.00"))
        self.assertEqual(result.amount, D("6800.00"))


if __name__ == "__main__":
    unittest.main()
