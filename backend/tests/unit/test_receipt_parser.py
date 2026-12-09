import unittest
from datetime import date
from decimal import Decimal

from app.services.receipt_parser import (
    MAX_RAW_TEXT_CHARS,
    extract_amount,
    extract_date,
    extract_merchant,
    parse_receipt,
)

TODAY = date(2026, 12, 9)

# Sample OCR output, including the kind of noise Tesseract produces.
GROCERY = """\
TRADER JOE'S
123 Main Street
Springfield, IL 62701
(217) 555-0142
STORE #482

ORGANIC BANANAS        1.29
WHOLE MILK 1 GAL       4.49
SOURDOUGH BREAD        3.99
2 @ 2.50 AVOCADOS      5.00

SUBTOTAL              14.77
TAX 2.25%              0.33
TOTAL                 15.10
VISA ************4821 15.10

ITEMS SOLD 5
12/07/2026 06:42 PM
THANK YOU FOR SHOPPING
"""

RESTAURANT = """\
Welcome to
The Golden Spoon
482 Harbor Blvd, Suite 3
Server: Maria    Table 12
Date: Dec 5, 2026  7:48 PM

2 Pasta Primavera      $31.00
1 House Salad           $9.50
2 Iced Tea              $7.00

Sub Total              $47.50
Sales Tax               $3.92
Total Due              $51.42

Suggested tip 18%  $9.26
Suggested tip 20% $10.28
"""

GAS_STATION = """\
SHELL
4410 ROUTE 9 NORTH
INVOICE# 0048213
2026-11-30 08:15

PUMP 04  REGULAR
GALLONS      11.482
PRICE/GAL     3.199
FUEL SALE     36.73

TOTAL
$ 36.73
DEBIT         36.73
"""

CASH_RECEIPT = """\
CORNER HARDWARE CO.
Tel 555-201-8844

HEX BOLTS 10PK        6,49
WOOD GLUE             8.99

SUBTOTAL             15.48
TAX                   1.28
TOTAL                16.76
CASH                 20.00
CHANGE                3.24
11/28/26
"""

NO_TOTAL_KEYWORD = """\
Joe's Coffee
Latte          4.75
Muffin         3.25
               8.00
"""

GARBAGE = """\
~~ ,. ;;
|||  --
"""


class ReceiptParserFixtureTests(unittest.TestCase):
    def test_grocery_receipt(self):
        result = parse_receipt(GROCERY, today=TODAY)
        self.assertEqual(result.amount, Decimal("15.10"))
        self.assertEqual(result.amount_confidence, 0.9)
        self.assertEqual(result.date, date(2026, 12, 7))
        self.assertEqual(result.merchant, "Trader Joe's")
        self.assertEqual(result.merchant_confidence, 0.6)
        self.assertIn("SOURDOUGH BREAD", result.raw_text)

    def test_restaurant_receipt_ignores_tip_suggestions_and_greeting(self):
        result = parse_receipt(RESTAURANT, today=TODAY)
        self.assertEqual(result.amount, Decimal("51.42"))
        self.assertEqual(result.date, date(2026, 12, 5))
        self.assertEqual(result.date_confidence, 0.9)
        self.assertEqual(result.merchant, "The Golden Spoon")
        # Not the first line, so less certain.
        self.assertEqual(result.merchant_confidence, 0.4)

    def test_gas_station_total_on_the_line_below_its_label(self):
        result = parse_receipt(GAS_STATION, today=TODAY)
        self.assertEqual(result.amount, Decimal("36.73"))
        self.assertEqual(result.amount_confidence, 0.9)
        self.assertEqual(result.date, date(2026, 11, 30))
        self.assertEqual(result.merchant, "Shell")

    def test_cash_receipt_uses_total_not_cash_tendered(self):
        result = parse_receipt(CASH_RECEIPT, today=TODAY)
        self.assertEqual(result.amount, Decimal("16.76"))
        self.assertEqual(result.date, date(2026, 11, 28))
        self.assertEqual(result.date_confidence, 0.7)
        self.assertEqual(result.merchant, "Corner Hardware Co")

    def test_without_a_total_keyword_falls_back_to_largest_amount(self):
        result = parse_receipt(NO_TOTAL_KEYWORD, today=TODAY)
        self.assertEqual(result.amount, Decimal("8.00"))
        self.assertEqual(result.amount_confidence, 0.3)
        self.assertIsNone(result.date)
        self.assertEqual(result.date_confidence, 0.0)
        self.assertEqual(result.merchant, "Joe's Coffee")

    def test_unreadable_text_returns_nothing(self):
        for text in (GARBAGE, "", None, "   \n\n"):
            with self.subTest(text=text):
                result = parse_receipt(text, today=TODAY)
                self.assertIsNone(result.amount)
                self.assertIsNone(result.date)
                self.assertIsNone(result.merchant)
                self.assertEqual(result.amount_confidence, 0.0)

    def test_raw_text_is_bounded(self):
        result = parse_receipt("TOTAL 1.00\n" + "x" * 20000, today=TODAY)
        self.assertLessEqual(len(result.raw_text), MAX_RAW_TEXT_CHARS)


class AmountTests(unittest.TestCase):
    def amount(self, *lines):
        return extract_amount(list(lines))

    def test_thousands_separator_and_currency_symbol(self):
        self.assertEqual(self.amount("TOTAL $1,234.56"), (Decimal("1234.56"), 0.9))

    def test_decimal_comma_and_stray_space_from_ocr(self):
        self.assertEqual(self.amount("TOTAL 12,34")[0], Decimal("12.34"))
        self.assertEqual(self.amount("TOTAL 12. 34")[0], Decimal("12.34"))

    def test_grand_total_beats_item_lines_and_subtotal(self):
        amount, confidence = self.amount(
            "TV 899.00", "SUBTOTAL 899.00", "TAX 74.17", "GRAND TOTAL 973.17", "TOTAL SAVINGS 150.00"
        )
        self.assertEqual(amount, Decimal("973.17"))
        self.assertEqual(confidence, 0.9)

    def test_card_line_is_a_medium_confidence_total(self):
        self.assertEqual(self.amount("Widget 5.00", "MASTERCARD 5.41"), (Decimal("5.41"), 0.6))

    def test_dates_and_long_numbers_are_not_amounts(self):
        self.assertEqual(self.amount("12.07.2026", "REF 4821.123456", "CARD 4111111111111111"), (None, 0.0))

    def test_zero_is_not_a_total(self):
        self.assertEqual(self.amount("TOTAL 0.00"), (None, 0.0))


class DateTests(unittest.TestCase):
    def parsed(self, text):
        return extract_date(text, today=TODAY)

    def test_formats(self):
        cases = {
            "2026-12-01": (date(2026, 12, 1), 0.9),
            "2026/12/01 14:22": (date(2026, 12, 1), 0.9),
            "12/01/2026": (date(2026, 12, 1), 0.8),
            "12-01-26": (date(2026, 12, 1), 0.7),
            "December 1, 2026": (date(2026, 12, 1), 0.9),
            "Dec. 1st 2026": (date(2026, 12, 1), 0.9),
            "1 Dec 2026": (date(2026, 12, 1), 0.9),
            "01-DEC-26": (date(2026, 12, 1), 0.8),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.parsed(text), expected)

    def test_ambiguous_numeric_date_is_read_month_first(self):
        self.assertEqual(self.parsed("03/04/2026")[0], date(2026, 3, 4))

    def test_day_first_is_used_only_when_month_first_is_impossible(self):
        self.assertEqual(self.parsed("25/03/2026"), (date(2026, 3, 25), 0.6))

    def test_future_and_ancient_dates_are_rejected(self):
        self.assertEqual(self.parsed("12/25/2026"), (None, 0.0))
        self.assertEqual(self.parsed("01/01/2019"), (None, 0.0))
        self.assertEqual(self.parsed("13/13/2026"), (None, 0.0))

    def test_most_confident_date_wins_over_an_earlier_weaker_one(self):
        text = "Member since 01/02/24\nDate: 2026-12-08"
        self.assertEqual(self.parsed(text), (date(2026, 12, 8), 0.9))


class MerchantTests(unittest.TestCase):
    def test_skips_addresses_phones_and_urls(self):
        lines = ["1200 Market St.", "(415) 555-0100", "www.bluebottle.com", "BLUE BOTTLE COFFEE"]
        self.assertEqual(extract_merchant(lines), ("Blue Bottle Coffee", 0.4))

    def test_strips_ocr_decoration_and_keeps_mixed_case(self):
        self.assertEqual(extract_merchant(["*** Whole Foods Market ***"]), ("Whole Foods Market", 0.6))

    def test_only_looks_near_the_top(self):
        lines = ["12345"] * 8 + ["Late Name"]
        self.assertEqual(extract_merchant(lines), (None, 0.0))


if __name__ == "__main__":
    unittest.main()
