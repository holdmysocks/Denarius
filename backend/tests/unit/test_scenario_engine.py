import unittest
from datetime import date
from decimal import Decimal

from pydantic import TypeAdapter, ValidationError

from app.models.account import AccountType
from app.schemas.planning import Adjustment, ProjectIn, ScenarioCreate
from app.services.projection import Flow, occurrences
from app.services.scenario_engine import (
    ExtraPayment,
    Loan,
    ScenarioAccount,
    amortize,
    apply_adjustments,
    baseline_forecast_flows,
    next_payment_date,
    project_scenario,
    split_flow,
)

D = Decimal
TODAY = date(2027, 1, 10)


def loan(balance="1200", rate="0", payment="100", first=date(2027, 2, 1)) -> Loan:
    return Loan("mort", "Mortgage", D(balance), D(rate), D(payment), first)


class NextPaymentDateTests(unittest.TestCase):
    def test_month_end_start_clamps_but_does_not_drift(self):
        self.assertEqual(next_payment_date(date(2025, 1, 31), date(2027, 2, 10)), date(2027, 2, 28))
        self.assertEqual(next_payment_date(date(2025, 1, 31), date(2027, 2, 28)), date(2027, 3, 31))
        self.assertEqual(next_payment_date(date(2025, 1, 31), date(2028, 2, 1)), date(2028, 2, 29))

    def test_payment_day_itself_moves_to_next_month(self):
        self.assertEqual(next_payment_date(date(2025, 6, 15), date(2027, 1, 15)), date(2027, 2, 15))
        self.assertEqual(next_payment_date(date(2025, 6, 15), date(2027, 1, 14)), date(2027, 1, 15))

    def test_year_rollover_and_future_start(self):
        self.assertEqual(next_payment_date(date(2025, 6, 15), date(2026, 12, 20)), date(2027, 1, 15))
        self.assertEqual(next_payment_date(date(2027, 5, 1), date(2027, 1, 10)), date(2027, 6, 1))


class AmortizeTests(unittest.TestCase):
    def test_zero_interest_pays_off_on_schedule(self):
        schedule = amortize(loan())
        self.assertEqual(len(schedule.rows), 12)
        self.assertEqual(schedule.payoff_date, date(2028, 1, 1))
        self.assertEqual(schedule.total_interest, D("0.00"))
        self.assertEqual(schedule.balance_on(date(2027, 1, 31)), D("1200"))
        self.assertEqual(schedule.balance_on(date(2027, 2, 1)), D("1100.00"))
        self.assertEqual(schedule.balance_on(date(2030, 1, 1)), D("0.00"))

    def test_monthly_extra_halves_the_term(self):
        schedule = amortize(loan(), [ExtraPayment(D("100"), TODAY, True)])
        self.assertEqual(len(schedule.rows), 6)
        self.assertEqual(schedule.payoff_date, date(2027, 7, 1))

    def test_monthly_extra_only_applies_from_its_start(self):
        schedule = amortize(loan(), [ExtraPayment(D("100"), date(2027, 6, 15), True)])
        # 5 payments of 100, then 200 from July: 1200 - 500 = 700 -> 4 more (last is 100).
        self.assertEqual([r.principal for r in schedule.rows[:6]], [D("100")] * 5 + [D("200")])
        self.assertEqual(len(schedule.rows), 9)

    def test_one_off_extra_is_applied_once_with_the_next_payment(self):
        schedule = amortize(loan(), [ExtraPayment(D("500"), date(2027, 3, 15), False)])
        self.assertEqual([r.principal for r in schedule.rows[:4]], [D("100"), D("100"), D("600"), D("100")])
        self.assertEqual(len(schedule.rows), 7)

    def test_one_off_dated_before_the_first_payment_goes_with_it(self):
        schedule = amortize(loan(), [ExtraPayment(D("500"), date(2026, 12, 1), False)])
        self.assertEqual(schedule.rows[0].principal, D("600"))
        self.assertEqual(schedule.rows[1].principal, D("100"))

    def test_extra_never_overpays_the_balance(self):
        schedule = amortize(loan(), [ExtraPayment(D("5000"), TODAY, False, "chk")])
        self.assertEqual(len(schedule.rows), 1)
        self.assertEqual(schedule.rows[0].principal, D("1200"))
        self.assertEqual(schedule.rows[0].balance, D("0.00"))
        # Only what was still owed after the regular 100 is taken from cash.
        self.assertEqual(schedule.rows[0].extras, (("chk", D("1100")),))

    def test_extras_record_what_was_applied_and_from_where(self):
        schedule = amortize(
            loan(), [ExtraPayment(D("100"), TODAY, True, "chk"), ExtraPayment(D("50"), date(2027, 3, 1), False, None)]
        )
        self.assertEqual(schedule.rows[0].extras, (("chk", D("100")),))
        self.assertEqual(schedule.rows[1].extras, (("chk", D("100")), (None, D("50"))))
        self.assertEqual(amortize(loan()).rows[0].extras, ())

    def test_interest_accrues_on_the_falling_balance(self):
        schedule = amortize(loan("10000", "12", "1000"))
        self.assertEqual(schedule.rows[0].interest, D("100.00"))
        self.assertEqual(schedule.rows[0].principal, D("900.00"))
        self.assertEqual(schedule.rows[1].interest, D("91.00"))
        self.assertEqual(schedule.total_interest, sum(r.interest for r in schedule.rows))
        self.assertEqual(schedule.rows[-1].balance, D("0.00"))

    def test_extra_payments_save_interest_and_time(self):
        base = amortize(loan("250000", "6.5", "1580.17"))
        faster = amortize(loan("250000", "6.5", "1580.17"), [ExtraPayment(D("200"), TODAY, True)])
        self.assertLess(len(faster.rows), len(base.rows))
        self.assertLess(faster.total_interest, base.total_interest)
        self.assertLess(faster.payoff_date, base.payoff_date)

    def test_payment_that_does_not_cover_interest_never_pays_off(self):
        schedule = amortize(loan("10000", "12", "50"))
        self.assertIsNone(schedule.payoff_date)
        self.assertEqual(schedule.rows[-1].balance, D("10000"))

    def test_paid_off_loan_has_no_schedule(self):
        schedule = amortize(loan("0"))
        self.assertEqual(schedule.rows, [])
        self.assertIsNone(schedule.payoff_date)


def pay() -> Flow:
    return Flow("pay", "Pay", "chk", D("3000"), date(2027, 1, 31), "monthly", "income")


def rent() -> Flow:
    return Flow("rent", "Rent", "chk", D("-1000"), date(2027, 1, 15), "monthly", "bill")


class AdjustmentTests(unittest.TestCase):
    end = date(2027, 6, 30)

    def test_split_keeps_the_month_end_schedule(self):
        before, after = split_flow(pay(), date(2027, 3, 15))
        self.assertEqual(occurrences(before, TODAY, self.end), [date(2027, 1, 31), date(2027, 2, 28)])
        self.assertEqual(
            occurrences(after, TODAY, self.end),
            [date(2027, 3, 28), date(2027, 4, 28), date(2027, 5, 28), date(2027, 6, 28)],
        )

    def test_split_before_the_first_date_keeps_the_whole_flow(self):
        before, after = split_flow(pay(), date(2027, 1, 1))
        self.assertIsNone(before)
        self.assertEqual(after, pay())

    def test_income_change_applies_from_its_date_only(self):
        adj = [{"type": "income_change", "recurring_item_id": "pay", "new_amount": D("3500"), "start_date": date(2027, 3, 1)}]
        flows, extras = apply_adjustments([pay(), rent()], adj, TODAY)
        self.assertEqual(extras, {})
        amounts = sorted(
            (d, f.amount) for f in flows if f.id.startswith("pay") for d in occurrences(f, TODAY, date(2027, 4, 30))
        )
        self.assertEqual(
            amounts,
            [(date(2027, 1, 31), D("3000")), (date(2027, 2, 28), D("3000")),
             (date(2027, 3, 28), D("3500")), (date(2027, 4, 28), D("3500"))],
        )

    def test_change_on_an_expense_keeps_it_an_outflow(self):
        adj = [{"type": "income_change", "recurring_item_id": "rent", "new_amount": D("1200"), "start_date": TODAY}]
        flows, _ = apply_adjustments([rent()], adj, TODAY)
        self.assertEqual([f.amount for f in flows], [D("-1200")])

    def test_remove_recurring_stops_it_from_the_date(self):
        adj = [{"type": "remove_recurring", "recurring_item_id": "rent", "start_date": date(2027, 3, 1)}]
        flows, _ = apply_adjustments([pay(), rent()], adj, TODAY)
        rent_dates = [d for f in flows if f.id == "rent" for d in occurrences(f, TODAY, self.end)]
        self.assertEqual(rent_dates, [date(2027, 1, 15), date(2027, 2, 15)])

    def test_remove_without_a_date_removes_from_today(self):
        adj = [{"type": "remove_recurring", "recurring_item_id": "rent", "start_date": None}]
        flows, _ = apply_adjustments([rent()], adj, TODAY)
        self.assertEqual([d for f in flows for d in occurrences(f, TODAY, self.end)], [])

    def test_one_off_and_new_recurring_are_added_with_the_right_sign(self):
        adj = [
            {"type": "one_off", "name": "Car", "account_id": "chk", "amount": D("8000"), "direction": "expense", "date": date(2027, 2, 1)},
            {"type": "add_recurring", "name": "Side job", "account_id": "chk", "amount": D("400"),
             "direction": "income", "frequency": "biweekly", "start_date": date(2027, 2, 5), "end_date": date(2027, 3, 5)},
        ]
        flows, _ = apply_adjustments([], adj, TODAY)
        self.assertEqual([(f.amount, f.frequency, f.kind, f.carry_overdue) for f in flows],
                         [(D("-8000"), None, "scenario", False), (D("400"), "biweekly", "scenario", False)])
        self.assertEqual(len(occurrences(flows[1], TODAY, self.end)), 3)

    def test_extra_loan_payment_registers_the_extra_and_the_cash_leg(self):
        adj = [{"type": "extra_loan_payment", "loan_account_id": "mort", "amount": D("200"),
                "frequency": "monthly", "start_date": date(2027, 2, 1), "source_account_id": "chk"}]
        flows, extras = apply_adjustments([], adj, TODAY)
        self.assertEqual(extras, {"mort": [ExtraPayment(D("200"), date(2027, 2, 1), True, "chk")]})
        # The cash leg is created later, on the loan's own payment dates.
        self.assertEqual(flows, [])

        no_source = dict(adj[0], source_account_id=None, frequency="once")
        flows, extras = apply_adjustments([], [no_source], TODAY)
        self.assertEqual(flows, [])
        self.assertEqual((extras["mort"][0].monthly, extras["mort"][0].source_account_id), (False, None))

    def test_unknown_item_is_ignored_and_unknown_type_rejected(self):
        adj = [{"type": "remove_recurring", "recurring_item_id": "gone", "start_date": None}]
        self.assertEqual(apply_adjustments([rent()], adj, TODAY)[0], [rent()])
        with self.assertRaises(ValueError):
            apply_adjustments([], [{"type": "win_lottery"}], TODAY)

    def test_the_real_flow_list_is_never_modified(self):
        original = [pay(), rent()]
        snapshot = list(original)
        apply_adjustments(original, [{"type": "remove_recurring", "recurring_item_id": "rent", "start_date": None}], TODAY)
        self.assertEqual(original, snapshot)


class ProjectScenarioTests(unittest.TestCase):
    def setUp(self):
        self.accounts = [
            ScenarioAccount("chk", "Checking", AccountType.checking, D("5000"), True),
            ScenarioAccount("house", "House", AccountType.property, D("300000"), False),
            ScenarioAccount("mort", "Mortgage", AccountType.mortgage, D("-200000"), False),
            ScenarioAccount("card", "Card", AccountType.credit_card, D("-500"), False),
        ]
        self.flows = [pay(), rent()]
        self.loans = [Loan("mort", "Mortgage", D("200000"), D("6"), D("1500"), date(2027, 2, 1))]

    def run_scenario(self, adjustments, months=12):
        return project_scenario(self.accounts, self.flows, self.loans, adjustments, TODAY, months)

    def test_no_adjustments_means_scenario_equals_baseline(self):
        result = self.run_scenario([])
        self.assertEqual(result.baseline, result.scenario)
        self.assertEqual((result.liquid_delta, result.net_worth_delta), (D("0"), D("0")))
        self.assertEqual(len(result.baseline.points), 13)
        self.assertEqual(result.baseline.points[0].date, TODAY)
        self.assertEqual(result.end, date(2028, 1, 10))
        self.assertEqual(result.loans[0].months_saved, 0)

    def test_baseline_values_follow_cash_flows_and_amortisation(self):
        result = self.run_scenario([], months=1)
        first, last = result.baseline.points
        # Day 0: nothing has moved. Net worth = 5000 + 300000 - 200000 - 500.
        self.assertEqual((first.liquid, first.net_worth), (D("5000"), D("104500")))
        # By 10 Feb: +3000 pay, -1000 rent; mortgage paid 1500 of which 1000 interest.
        self.assertEqual(last.liquid, D("7000"))
        self.assertEqual(last.net_worth, D("7000") + D("300000") - D("199500.00") - D("500"))

    def test_one_off_purchase_lowers_cash_and_net_worth_by_its_amount(self):
        adj = [{"type": "one_off", "name": "Car", "account_id": "chk", "amount": D("8000"), "direction": "expense", "date": date(2027, 2, 1)}]
        result = self.run_scenario(adj)
        self.assertEqual(result.liquid_delta, D("-8000"))
        self.assertEqual(result.net_worth_delta, D("-8000"))
        # 5000 - 1000 + 3000 - 8000 = -1000 on Feb 1, then rent again on Feb 15.
        self.assertEqual(result.scenario.min_liquid_date, date(2027, 2, 15))
        self.assertEqual(result.scenario.min_liquid, D("-2000"))
        self.assertEqual(result.baseline.min_liquid, D("4000"))  # 5000 - 1000 rent on Jan 15

    def test_income_change_accumulates_from_its_date(self):
        adj = [{"type": "income_change", "recurring_item_id": "pay", "new_amount": D("3500"), "start_date": date(2027, 7, 1)}]
        result = self.run_scenario(adj)
        # Jul..Dec paydays inside the horizon: 6 x 500.
        self.assertEqual(result.liquid_delta, D("3000"))

    def test_extra_loan_payments_save_interest_and_shorten_the_loan(self):
        adj = [{"type": "extra_loan_payment", "loan_account_id": "mort", "amount": D("500"),
                "frequency": "monthly", "start_date": date(2027, 2, 1), "source_account_id": "chk"}]
        result = self.run_scenario(adj)
        comparison = result.loans[0]
        self.assertGreater(comparison.months_saved, 0)
        self.assertGreater(comparison.interest_saved, D("0"))
        self.assertLess(comparison.scenario_payoff_date, comparison.baseline_payoff_date)
        self.assertEqual(comparison.interest_saved, comparison.baseline_interest - comparison.scenario_interest)
        # 12 extras leave checking inside the horizon, on the loan's payment
        # dates (1 Feb .. 1 Jan).
        self.assertEqual(result.liquid_delta, D("-6000"))
        # Cash became equity, and less interest accrued, so net worth is up.
        self.assertGreater(result.net_worth_delta, D("0"))
        self.assertLess(result.net_worth_delta, D("500"))

    def test_extra_cash_leaves_on_the_loan_payment_date_not_the_start_date(self):
        adj = [{"type": "extra_loan_payment", "loan_account_id": "mort", "amount": D("500"),
                "frequency": "monthly", "start_date": TODAY, "source_account_id": "chk"}]
        # One month: today 10 Jan .. 10 Feb. The only loan payment is 1 Feb.
        result = self.run_scenario(adj, months=1)
        self.assertEqual(result.liquid_delta, D("-500"))
        self.assertEqual(result.net_worth_delta, D("0"))  # 500 cash became 500 equity

    def test_extra_without_a_source_account_leaves_cash_alone(self):
        adj = [{"type": "extra_loan_payment", "loan_account_id": "mort", "amount": D("500"),
                "frequency": "once", "start_date": TODAY, "source_account_id": None}]
        result = self.run_scenario(adj, months=1)
        self.assertEqual(result.liquid_delta, D("0"))
        self.assertEqual(result.net_worth_delta, D("500"))

    def test_cash_leg_of_extra_payments_stops_at_payoff(self):
        self.loans = [Loan("mort", "Mortgage", D("1200"), D("0"), D("100"), date(2027, 2, 1))]
        self.accounts[2] = ScenarioAccount("mort", "Mortgage", AccountType.mortgage, D("-1200"), False)
        adj = [{"type": "extra_loan_payment", "loan_account_id": "mort", "amount": D("100"),
                "frequency": "monthly", "start_date": date(2027, 2, 1), "source_account_id": "chk"}]
        result = self.run_scenario(adj, months=24)
        self.assertEqual(result.loans[0].scenario_payoff_date, date(2027, 7, 1))
        self.assertEqual(result.loans[0].months_saved, 6)
        self.assertEqual(result.liquid_delta, D("-600"))  # six extras, then none
        self.assertEqual(result.net_worth_delta, D("-600"))  # both paid off by the horizon

    def test_extra_on_an_unknown_loan_changes_nothing_on_the_loan_side(self):
        adj = [{"type": "extra_loan_payment", "loan_account_id": "nope", "amount": D("100"),
                "frequency": "once", "start_date": date(2027, 2, 1), "source_account_id": "chk"}]
        result = self.run_scenario(adj)
        self.assertEqual((result.liquid_delta, result.net_worth_delta), (D("0"), D("0")))

    def test_horizon_from_a_month_end_and_leap_year(self):
        result = project_scenario(self.accounts, self.flows, self.loans, [], date(2027, 8, 31), 6)
        self.assertEqual([p.date for p in result.baseline.points][-1], date(2028, 2, 29))
        self.assertEqual(result.end, date(2028, 2, 29))

    def test_months_must_be_positive(self):
        with self.assertRaises(ValueError):
            self.run_scenario([], months=0)


class AdjustmentSchemaTests(unittest.TestCase):
    adapter = TypeAdapter(list[Adjustment])
    item = "7f3d7b0e-3a50-4a55-9b1e-0f6c2c0f4c11"

    def test_round_trip_through_json_storage(self):
        raw = [
            {"type": "income_change", "recurring_item_id": self.item, "new_amount": "3500.00", "start_date": "2027-03-01"},
            {"type": "remove_recurring", "recurring_item_id": self.item},
            {"type": "one_off", "name": "Car", "account_id": self.item, "amount": "8000", "date": "2027-02-01"},
            {"type": "add_recurring", "name": "Gym", "account_id": self.item, "amount": "40", "start_date": "2027-02-01"},
            {"type": "extra_loan_payment", "loan_account_id": self.item, "amount": "200", "start_date": "2027-02-01"},
        ]
        parsed = self.adapter.validate_python(raw)
        stored = self.adapter.dump_python(parsed, mode="json")
        self.assertEqual(self.adapter.validate_python(stored), parsed)
        self.assertEqual(parsed[2].direction, "expense")
        self.assertEqual(parsed[3].frequency, "monthly")
        self.assertIsInstance(stored[0]["start_date"], str)

        # The engine accepts exactly what the API hands it.
        flows, extras = apply_adjustments([], [a.model_dump() for a in parsed], TODAY)
        self.assertEqual(len(flows), 2)
        self.assertEqual(list(extras), [self.item])
        self.assertIsNone(extras[self.item][0].source_account_id)

    def test_invalid_adjustments_are_rejected(self):
        bad = [
            {"type": "win_lottery"},
            {"type": "one_off", "name": "Car", "account_id": self.item, "amount": "0", "date": "2027-02-01"},
            {"type": "one_off", "name": "", "account_id": self.item, "amount": "5", "date": "2027-02-01"},
            {"type": "income_change", "recurring_item_id": self.item, "new_amount": "-1", "start_date": "2027-02-01"},
            {"type": "add_recurring", "name": "Gym", "account_id": self.item, "amount": "40",
             "start_date": "2027-02-01", "end_date": "2027-01-01"},
            {"type": "add_recurring", "name": "Gym", "account_id": self.item, "amount": "40",
             "start_date": "2027-02-01", "frequency": "daily"},
            {"type": "extra_loan_payment", "loan_account_id": self.item, "amount": "99999999999999", "start_date": "2027-02-01"},
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(ValidationError):
                self.adapter.validate_python([raw])

    def test_request_limits(self):
        with self.assertRaises(ValidationError):
            ProjectIn(months=0)
        with self.assertRaises(ValidationError):
            ProjectIn(months=121)
        too_many = [{"type": "remove_recurring", "recurring_item_id": self.item}] * 51
        with self.assertRaises(ValidationError):
            ScenarioCreate(name="Big", adjustments=too_many)
        self.assertEqual(ProjectIn().months, 12)
        self.assertFalse(ProjectIn().include_extra_expenses)
        self.assertFalse(ProjectIn().include_budgets)
        self.assertFalse(ProjectIn().exclude_overlapping_budgets)


class BaselineForecastFlowTests(unittest.TestCase):
    def test_baseline_forecast_flows_preserve_day_zero_and_project_yearly_totals(self):
        accounts = [ScenarioAccount("chk", "Checking", AccountType.checking, D("10000"), True)]
        extra_and_budget = baseline_forecast_flows(
            "chk",
            TODAY,
            extra_expenses=[
                ("e1", "Gas", D("150"), "monthly"),
                ("e2", "Vacation", D("1200"), "yearly"),
                ("e3", "Zero", D("0"), "monthly"),
            ],
            budgets=[
                ("b1", "cat-rent", "Rent", D("1000")),
                ("b2", "cat-food", "Groceries", D("500")),
            ],
            expense_category_ids={"cat-rent"},
            exclude_overlapping_budgets=False,
        )
        result = project_scenario(accounts, extra_and_budget, [], [], TODAY, months=12)
        # Day 0 unchanged
        self.assertEqual(result.baseline.points[0].liquid, D("10000"))
        # 12 * (150 + 1000 + 500) + 1200 = 21000 deducted over 12 months
        self.assertEqual(result.baseline.points[-1].liquid, D("10000") - D("21000"))

    def test_exclude_overlapping_budgets_skips_recurring_categories(self):
        accounts = [ScenarioAccount("chk", "Checking", AccountType.checking, D("10000"), True)]
        flows = baseline_forecast_flows(
            "chk",
            TODAY,
            budgets=[
                ("b1", "cat-rent", "Rent", D("1000")),
                ("b2", "cat-food", "Groceries", D("500")),
            ],
            expense_category_ids={"cat-rent"},
            exclude_overlapping_budgets=True,
        )
        self.assertEqual([f.name for f in flows], ["Groceries"])
        result = project_scenario(accounts, flows, [], [], TODAY, months=12)
        self.assertEqual(result.baseline.points[-1].liquid, D("10000") - D("6000"))


if __name__ == "__main__":
    unittest.main()
