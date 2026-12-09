import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from dateutil.relativedelta import relativedelta

from app.models.recurring_item import RecurringFrequency as F
from app.services.subscription_detection import (
    TxnRow,
    detect_cadence,
    detect_price_drift,
    detect_subscriptions,
    drift_key,
    monthly_cost,
    normalize_payee,
    yearly_cost,
)

TODAY = date(2026, 12, 9)


def txn(day: date, amount, description="Netflix", **kwargs) -> TxnRow:
    return TxnRow(date=day, amount=Decimal(str(amount)), description=description, id=uuid.uuid4(), **kwargs)


def monthly(start: date, count: int, amount="15.99", description="Netflix", jitter=(), **kwargs):
    """`count` monthly payments from `start`; jitter[i] shifts payment i by days."""
    return [
        txn(start + relativedelta(months=i) + timedelta(days=jitter[i] if i < len(jitter) else 0),
            amount, description, **kwargs)
        for i in range(count)
    ]


def every(days: int, last: date, count: int, amount, description, **kwargs):
    return [txn(last - timedelta(days=days * i), amount, description, **kwargs) for i in range(count)][::-1]


class NormalizePayeeTests(unittest.TestCase):
    def test_reference_numbers_case_and_punctuation_are_ignored(self):
        self.assertEqual(normalize_payee("NETFLIX.COM *4821"), "netflix com")
        self.assertEqual(normalize_payee("Netflix.com 9930"), "netflix com")
        self.assertEqual(normalize_payee("  Spotify   AB 2026-11-02 "), "spotify ab")

    def test_all_digit_description_keeps_its_digits(self):
        self.assertEqual(normalize_payee("7-11"), "7 11")

    def test_empty(self):
        self.assertEqual(normalize_payee(None), "")
        self.assertEqual(normalize_payee(" - "), "")


class CostTests(unittest.TestCase):
    def test_monthly_and_yearly_cost_per_frequency(self):
        self.assertEqual(yearly_cost(Decimal("10"), F.weekly), Decimal("520.00"))
        self.assertEqual(monthly_cost(Decimal("10"), F.weekly), Decimal("43.33"))
        self.assertEqual(yearly_cost(Decimal("10"), F.biweekly), Decimal("260.00"))
        self.assertEqual(monthly_cost(Decimal("15.99"), F.monthly), Decimal("15.99"))
        self.assertEqual(monthly_cost(Decimal("30"), F.quarterly), Decimal("10.00"))
        self.assertEqual(yearly_cost(Decimal("30"), F.semiannually), Decimal("60.00"))
        self.assertEqual(monthly_cost(Decimal("120"), F.annually), Decimal("10.00"))


class CadenceTests(unittest.TestCase):
    def _dates(self, gaps, start=date(2026, 1, 5)):
        out = [start]
        for g in gaps:
            out.append(out[-1] + timedelta(days=g))
        return out

    def test_each_cadence_is_recognised(self):
        cases = {
            F.weekly: [7, 7, 7, 7],
            F.biweekly: [14, 14, 14],
            F.monthly: [31, 28, 31],
            F.quarterly: [90, 92],
            F.semiannually: [181, 184],
            F.annually: [365],
        }
        for frequency, gaps in cases.items():
            with self.subTest(frequency=frequency):
                self.assertEqual(detect_cadence(self._dates(gaps)).frequency, frequency)

    def test_jitter_of_a_few_days_is_tolerated(self):
        self.assertEqual(detect_cadence(self._dates([29, 33, 27, 32, 30])).frequency, F.monthly)
        self.assertEqual(detect_cadence(self._dates([6, 8, 7, 9, 5])).frequency, F.weekly)
        self.assertEqual(detect_cadence(self._dates([360, 370])).frequency, F.annually)

    def test_too_few_occurrences(self):
        self.assertIsNone(detect_cadence([]))
        self.assertIsNone(detect_cadence([date(2026, 1, 1)]))
        self.assertIsNone(detect_cadence(self._dates([30])))  # two monthly payments
        self.assertIsNone(detect_cadence(self._dates([7, 7])))  # three weekly payments
        self.assertIsNone(detect_cadence(self._dates([91])))

    def test_irregular_gaps_are_rejected(self):
        self.assertIsNone(detect_cadence(self._dates([3, 12, 1, 20, 6, 9])))
        self.assertIsNone(detect_cadence(self._dates([30, 61, 30])))  # 2 of 3 fit: below 80%
        self.assertIsNone(detect_cadence(self._dates([20, 21, 22])))  # between biweekly and monthly
        self.assertIsNone(detect_cadence(self._dates([0, 0, 0])))  # same-day purchases

    def test_one_missed_payment_in_a_long_series_is_tolerated(self):
        self.assertEqual(detect_cadence(self._dates([30, 31, 30, 61, 30, 31])).frequency, F.monthly)

    def test_order_does_not_matter(self):
        dates = self._dates([30, 31, 30])
        self.assertEqual(detect_cadence(dates[::-1]).frequency, F.monthly)

    def test_only_recent_history_decides(self):
        # Chaotic early history, then twelve clean monthly payments.
        old = self._dates([2, 3, 2, 5], start=date(2024, 1, 1))
        recent = self._dates([30] * 11, start=date(2025, 1, 1))
        self.assertEqual(detect_cadence(old + recent).frequency, F.monthly)


class SubscriptionDetectionTests(unittest.TestCase):
    def test_monthly_subscription_is_detected_with_dates_and_costs(self):
        account, category = uuid.uuid4(), uuid.uuid4()
        rows = monthly(date(2026, 7, 3), 5, "15.99", "NETFLIX.COM 1234", account_id=account, category_id=category)
        (c,) = detect_subscriptions(rows, TODAY)
        self.assertEqual(c.key, "netflix com|monthly")
        self.assertEqual(c.name, "NETFLIX.COM 1234")
        self.assertEqual(c.frequency, F.monthly)
        self.assertEqual(c.typical_amount, Decimal("15.99"))
        self.assertEqual(c.last_date, date(2026, 11, 3))
        self.assertEqual(c.next_expected_date, date(2026, 12, 3))
        self.assertEqual(c.occurrences, 5)
        self.assertEqual(c.monthly_cost, Decimal("15.99"))
        self.assertEqual(c.yearly_cost, Decimal("191.88"))
        self.assertEqual((c.account_id, c.category_id), (account, category))
        self.assertEqual(set(c.transaction_ids), {r.id for r in rows})

    def test_weekly_quarterly_and_yearly(self):
        rows = (
            every(7, date(2026, 12, 5), 6, "4.50", "Milk round")
            + every(91, date(2026, 11, 1), 3, "45", "Water Co")
            + [txn(date(2025, 11, 20), "99", "Domain renewal"), txn(date(2026, 11, 21), "99", "Domain renewal")]
        )
        found = {c.key: c for c in detect_subscriptions(rows, TODAY)}
        self.assertEqual(
            set(found), {"milk round|weekly", "water co|quarterly", "domain renewal|annually"}
        )
        self.assertEqual(found["domain renewal|annually"].next_expected_date, date(2027, 11, 21))
        self.assertEqual(found["water co|quarterly"].yearly_cost, Decimal("180.00"))

    def test_sorted_by_yearly_cost(self):
        rows = monthly(date(2026, 7, 1), 5, "5", "Cheap") + monthly(date(2026, 7, 1), 5, "50", "Pricey")
        self.assertEqual([c.name for c in detect_subscriptions(rows, TODAY)], ["Pricey", "Cheap"])

    def test_date_jitter_and_small_amount_variation(self):
        rows = monthly(date(2026, 6, 10), 6, "20", "Gym", jitter=(0, 2, -3, 1, 4, -1))
        rows[2] = txn(rows[2].date, "20.80", "Gym")
        rows[4] = txn(rows[4].date, "21.50", "Gym")
        (c,) = detect_subscriptions(rows, TODAY)
        self.assertEqual(c.occurrences, 6)
        self.assertEqual(c.typical_amount, Decimal("20.00"))

    def test_last_amount_drives_cost_after_a_small_price_rise(self):
        rows = monthly(date(2026, 6, 5), 4, "10") + monthly(date(2026, 10, 5), 2, "11")
        (c,) = detect_subscriptions(rows, TODAY)
        self.assertEqual((c.typical_amount, c.last_amount), (Decimal("10.00"), Decimal("11.00")))
        self.assertEqual(c.yearly_cost, Decimal("132.00"))

    def test_frequent_grocery_shops_are_not_subscriptions(self):
        amounts = ["82.13", "45.60", "120.44", "23.10", "67.80", "91.25", "38.90", "110.02", "54.33", "76.49"]
        gaps = [3, 5, 2, 9, 4, 6, 1, 8, 3, 5]
        day, rows = date(2026, 9, 1), []
        for i in range(30):
            day += timedelta(days=gaps[i % len(gaps)])
            rows.append(txn(day, amounts[i % len(amounts)], "FreshMart"))
        self.assertEqual(detect_subscriptions(rows, TODAY), [])

    def test_weekly_shop_with_varying_totals_is_not_a_subscription(self):
        amounts = ["80", "140", "55", "110", "200", "35", "95", "170", "62", "128"]
        rows = [txn(date(2026, 10, 3) + timedelta(days=7 * i), a, "Supermarket") for i, a in enumerate(amounts)]
        self.assertEqual(detect_subscriptions(rows, TODAY), [])

    def test_a_lucky_regular_streak_at_a_busy_shop_is_rejected(self):
        noise_amounts = ["12", "31", "58", "7", "44", "95", "23", "66", "150", "81"]
        noise_gaps = [4, 9, 2, 13, 6, 3, 11, 5, 8, 2]
        day, rows = date(2026, 7, 2), []
        for amount, gap in zip(noise_amounts, noise_gaps):
            day += timedelta(days=gap)
            rows.append(txn(day, amount, "Corner Store"))
        rows += monthly(date(2026, 8, 15), 4, "300", "Corner Store")
        self.assertEqual(detect_subscriptions(rows, TODAY), [])

    def test_two_subscriptions_from_one_payee_at_different_cadences(self):
        rows = monthly(date(2026, 7, 1), 5, "2.99", "Apple") + [
            txn(date(2025, 11, 15), "99", "Apple"), txn(date(2026, 11, 15), "99", "Apple"),
        ]
        self.assertEqual(
            [c.key for c in detect_subscriptions(rows, TODAY)], ["apple|annually", "apple|monthly"]
        )

    def test_one_off_purchases_and_too_short_history(self):
        rows = [txn(date(2026, 11, 1), "500", "Laptop")] + monthly(date(2026, 10, 9), 2, "9", "New service")
        self.assertEqual(detect_subscriptions(rows, TODAY), [])

    def test_cancelled_subscription_is_not_suggested(self):
        rows = monthly(date(2026, 1, 5), 6, "12", "Old magazine")  # last paid June
        self.assertEqual(detect_subscriptions(rows, TODAY), [])

    def test_slightly_late_subscription_is_still_suggested(self):
        rows = monthly(date(2026, 7, 1), 4, "12", "Magazine")  # last paid 1 Oct... 69 days ago
        self.assertEqual(detect_subscriptions(rows, TODAY), [])
        (c,) = detect_subscriptions(rows, date(2026, 11, 20))  # 20 days late
        self.assertEqual(c.next_expected_date, date(2026, 11, 1))

    def test_soft_deleted_and_hidden_rows_are_excluded(self):
        deleted = datetime(2026, 11, 1, tzinfo=timezone.utc)
        self.assertEqual(detect_subscriptions(monthly(date(2026, 7, 3), 5, deleted_at=deleted), TODAY), [])
        self.assertEqual(detect_subscriptions(monthly(date(2026, 7, 3), 5, is_hidden=True), TODAY), [])
        # Deleting enough payments breaks the pattern.
        rows = monthly(date(2026, 9, 3), 3)
        rows[1] = txn(rows[1].date, "15.99", deleted_at=deleted)
        self.assertEqual(detect_subscriptions(rows, TODAY), [])

    def test_linked_income_and_transfer_rows_are_excluded(self):
        for kwargs in (
            {"recurring_item_id": uuid.uuid4()},
            {"type": "income"},
            {"type": "transfer"},
            {"is_transfer": True},
        ):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(detect_subscriptions(monthly(date(2026, 7, 3), 5, **kwargs), TODAY), [])

    def test_blank_descriptions_are_not_grouped(self):
        rows = monthly(date(2026, 7, 3), 5, description=None) + monthly(date(2026, 7, 3), 5, description="  ")
        self.assertEqual(detect_subscriptions(rows, TODAY), [])

    def test_existing_recurring_item_names_suppress_the_suggestion(self):
        rows = monthly(date(2026, 7, 3), 5, description="NETFLIX.COM 1234")
        self.assertEqual(detect_subscriptions(rows, TODAY, known_names=["Netflix"]), [])
        self.assertEqual(detect_subscriptions(rows, TODAY, known_names=["Netflix.com family plan"]), [])
        self.assertEqual(len(detect_subscriptions(rows, TODAY, known_names=["Spotify", ""])), 1)

    def test_ignored_keys_do_not_reappear(self):
        rows = monthly(date(2026, 7, 3), 5) + monthly(date(2026, 7, 3), 5, "9", "Spotify")
        found = detect_subscriptions(rows, TODAY, ignored_keys={"netflix|monthly"})
        self.assertEqual([c.key for c in found], ["spotify|monthly"])

    def test_deterministic_regardless_of_input_order(self):
        rows = monthly(date(2026, 7, 3), 5) + monthly(date(2026, 7, 9), 5, "9", "Spotify")
        self.assertEqual(detect_subscriptions(rows, TODAY), detect_subscriptions(rows[::-1], TODAY))

    def test_most_common_category_wins(self):
        a, b = uuid.uuid4(), uuid.uuid4()
        rows = monthly(date(2026, 7, 3), 3, category_id=a) + monthly(date(2026, 10, 3), 2, category_id=b)
        (c,) = detect_subscriptions(rows, TODAY)
        self.assertEqual(c.category_id, a)


class PriceDriftTests(unittest.TestCase):
    def _drift(self, amounts, configured="10", frequency=F.monthly, **kwargs):
        payments = [txn(date(2026, 1, 5) + relativedelta(months=i), a) for i, a in enumerate(amounts)]
        return detect_price_drift(Decimal(configured), frequency, payments, **kwargs)

    def test_no_history_or_unchanged_price(self):
        self.assertIsNone(self._drift([]))
        self.assertIsNone(self._drift(["10", "10", "10"]))

    def test_increase_reports_old_new_percent_and_annual_impact(self):
        d = self._drift(["10", "10", "10", "12.50"])
        self.assertEqual((d.old_amount, d.new_amount), (Decimal("10.00"), Decimal("12.50")))
        self.assertEqual(d.change, Decimal("2.50"))
        self.assertEqual(d.percent_change, Decimal("25.0"))
        self.assertEqual(d.annual_impact, Decimal("30.00"))
        self.assertEqual(d.direction, "increase")
        self.assertEqual(d.since_date, date(2026, 4, 5))
        self.assertEqual(d.occurrences, 1)
        self.assertEqual(d.previous_amount, Decimal("10.00"))

    def test_annual_impact_follows_frequency(self):
        self.assertEqual(self._drift(["11"], frequency=F.weekly).annual_impact, Decimal("52.00"))
        self.assertEqual(self._drift(["11"], frequency=F.quarterly).annual_impact, Decimal("4.00"))
        self.assertEqual(self._drift(["11"], frequency=F.annually).annual_impact, Decimal("1.00"))

    def test_decrease_is_reported_as_a_decrease(self):
        d = self._drift(["10", "8"])
        self.assertEqual((d.direction, d.change, d.percent_change), ("decrease", Decimal("-2.00"), Decimal("-20.0")))
        self.assertEqual(d.annual_impact, Decimal("-24.00"))

    def test_run_at_new_price_is_counted(self):
        d = self._drift(["10", "12", "12", "12"])
        self.assertEqual((d.occurrences, d.since_date), (3, date(2026, 2, 5)))

    def test_first_payment_differs_from_configured_amount(self):
        d = self._drift(["12"])
        self.assertEqual((d.new_amount, d.previous_amount, d.occurrences), (Decimal("12.00"), None, 1))

    def test_one_off_blip_followed_by_normal_price_is_not_drift(self):
        self.assertIsNone(self._drift(["10", "14", "10"]))

    def test_already_accepted_price_is_not_drift(self):
        self.assertIsNone(self._drift(["10", "10", "12"], configured="12"))

    def test_rounding_noise_is_ignored(self):
        self.assertIsNone(self._drift(["10.01"]))
        self.assertIsNone(self._drift(["100.90"], configured="100"))
        self.assertIsNotNone(self._drift(["101.50"], configured="100"))

    def test_payment_inside_configured_range_is_not_drift(self):
        kwargs = dict(amount_min=Decimal("60"), amount_max=Decimal("120"))
        self.assertIsNone(self._drift(["80", "115"], configured="90", **kwargs))
        self.assertEqual(self._drift(["80", "135"], configured="90", **kwargs).new_amount, Decimal("135.00"))

    def test_soft_deleted_payments_are_excluded(self):
        deleted = datetime(2026, 11, 1, tzinfo=timezone.utc)
        payments = [
            txn(date(2026, 1, 5), "10"),
            txn(date(2026, 2, 5), "15", deleted_at=deleted),
        ]
        self.assertIsNone(detect_price_drift(Decimal("10"), F.monthly, payments))

    def test_payment_order_does_not_matter(self):
        payments = [txn(date(2026, 3, 5), "12"), txn(date(2026, 1, 5), "10"), txn(date(2026, 2, 5), "10")]
        self.assertEqual(detect_price_drift(Decimal("10"), F.monthly, payments).new_amount, Decimal("12.00"))

    def test_drift_key_names_item_and_new_amount(self):
        item = uuid.uuid4()
        self.assertEqual(drift_key(item, Decimal("12.5")), f"{item}:12.50")


if __name__ == "__main__":
    unittest.main()
