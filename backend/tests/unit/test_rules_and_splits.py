"""Auto-categorisation rule matching and split validation (no database)."""
import unittest
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from pydantic import ValidationError

from app.models.transaction import TransactionType
from app.schemas.transaction import SplitIn, TransactionCreate, validate_splits
from app.schemas.transaction_rule import RuleCreate, RuleUpdate
from app.services.rule_service import pick_rule, rule_matches


def _rule(pattern, match_type="contains", amount_min=None, amount_max=None):
    return SimpleNamespace(
        pattern=pattern, match_type=match_type, amount_min=amount_min, amount_max=amount_max
    )


class RuleMatchingTests(unittest.TestCase):
    def test_contains_is_case_insensitive_and_ignores_extra_spaces(self):
        rule = _rule("lidl")
        self.assertTrue(rule_matches(rule, "Groceries at  LIDL Dublin", None))
        self.assertFalse(rule_matches(rule, "Aldi", None))

    def test_equals_needs_the_whole_description(self):
        rule = _rule("Netflix", "equals")
        self.assertTrue(rule_matches(rule, " netflix ", None))
        self.assertFalse(rule_matches(rule, "Netflix gift card", None))

    def test_starts_with(self):
        rule = _rule("amzn", "starts_with")
        self.assertTrue(rule_matches(rule, "AMZN Mktp 123", None))
        self.assertFalse(rule_matches(rule, "Refund AMZN", None))

    def test_blank_description_or_pattern_never_matches(self):
        self.assertFalse(rule_matches(_rule("x"), None, None))
        self.assertFalse(rule_matches(_rule("x"), "   ", None))
        self.assertFalse(rule_matches(_rule("  "), "anything", None))

    def test_amount_range_is_inclusive(self):
        rule = _rule("shell", amount_min=Decimal("20"), amount_max=Decimal("80"))
        self.assertTrue(rule_matches(rule, "Shell", Decimal("20.00")))
        self.assertTrue(rule_matches(rule, "Shell", Decimal("80.00")))
        self.assertFalse(rule_matches(rule, "Shell", Decimal("19.99")))
        self.assertFalse(rule_matches(rule, "Shell", Decimal("80.01")))

    def test_open_ended_range_and_unknown_amount(self):
        rule = _rule("shell", amount_min=Decimal("50"))
        self.assertTrue(rule_matches(rule, "Shell", Decimal("5000")))
        self.assertFalse(rule_matches(rule, "Shell", None))

    def test_first_rule_in_priority_order_wins(self):
        snack = _rule("shell", amount_max=Decimal("15"))
        fuel = _rule("shell")
        self.assertIs(pick_rule([snack, fuel], "Shell", Decimal("9.50")), snack)
        self.assertIs(pick_rule([snack, fuel], "Shell", Decimal("60")), fuel)
        self.assertIsNone(pick_rule([snack, fuel], "Tesco", Decimal("60")))


class RuleSchemaTests(unittest.TestCase):
    def test_pattern_is_trimmed_and_cannot_be_blank(self):
        self.assertEqual(RuleCreate(pattern="  lidl ", category_id=uuid.uuid4()).pattern, "lidl")
        with self.assertRaises(ValidationError):
            RuleCreate(pattern="   ", category_id=uuid.uuid4())

    def test_inverted_amount_range_is_rejected(self):
        with self.assertRaises(ValidationError):
            RuleCreate(pattern="x", category_id=uuid.uuid4(), amount_min=10, amount_max=5)

    def test_update_cannot_null_required_fields(self):
        with self.assertRaises(ValidationError):
            RuleUpdate(category_id=None)
        self.assertIsNone(RuleUpdate(account_id=None).account_id)


def _create(**overrides):
    values = dict(
        account_id=uuid.uuid4(),
        amount=Decimal("100.00"),
        type=TransactionType.expense,
        date=date(2026, 12, 1),
    )
    values.update(overrides)
    return TransactionCreate(**values)


def _parts(*amounts):
    return [{"category_id": str(uuid.uuid4()), "amount": a} for a in amounts]


class SplitValidationTests(unittest.TestCase):
    def test_splits_must_sum_to_the_total(self):
        self.assertEqual(len(_create(splits=_parts("60.00", "40.00")).splits), 2)
        with self.assertRaises(ValidationError):
            _create(splits=_parts("60.00", "39.99"))

    def test_decimal_sum_has_no_float_drift(self):
        validate_splits(
            [SplitIn(category_id=uuid.uuid4(), amount=Decimal(a)) for a in ("0.10", "0.20")],
            Decimal("0.30"),
        )

    def test_a_split_needs_two_parts(self):
        with self.assertRaises(ValidationError):
            _create(splits=_parts("100.00"))

    def test_split_cannot_also_have_a_category_or_be_a_transfer(self):
        with self.assertRaises(ValidationError):
            _create(category_id=uuid.uuid4(), splits=_parts("60.00", "40.00"))
        with self.assertRaises(ValidationError):
            _create(
                type=TransactionType.transfer,
                transfer_account_id=uuid.uuid4(),
                splits=_parts("60.00", "40.00"),
            )

    def test_split_parts_must_be_positive(self):
        with self.assertRaises(ValidationError):
            _create(splits=_parts("100.00", "0"))


if __name__ == "__main__":
    unittest.main()
