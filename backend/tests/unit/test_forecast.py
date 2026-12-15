import unittest
import uuid
from decimal import Decimal
from types import SimpleNamespace

from app.routers.forecast import _build_budget_lines


def _budget(category_id: uuid.UUID, name: str, amount: str):
    return SimpleNamespace(
        id=uuid.uuid4(),
        category_id=category_id,
        category=SimpleNamespace(name=name),
        amount=Decimal(amount),
    )


class ForecastBudgetOverlapTests(unittest.TestCase):
    def setUp(self):
        self.rent_id = uuid.uuid4()
        self.utilities_id = uuid.uuid4()
        self.groceries_id = uuid.uuid4()
        self.budgets = [
            _budget(self.rent_id, "Rent", "1800.00"),
            _budget(self.utilities_id, "Utilities", "250.00"),
            _budget(self.groceries_id, "Groceries", "600.00"),
        ]
        self.recurring_cats = {self.rent_id, self.utilities_id}

    def test_keep_overlapping_budgets_by_default(self):
        lines, overlap_count = _build_budget_lines(
            self.budgets, self.recurring_cats, exclude_overlapping=False
        )
        self.assertEqual(overlap_count, 2)
        self.assertEqual([line.name for line in lines], ["Rent", "Utilities", "Groceries"])

    def test_exclude_overlapping_budgets_skips_recurring_categories_and_keeps_count(self):
        lines, overlap_count = _build_budget_lines(
            self.budgets, self.recurring_cats, exclude_overlapping=True
        )
        self.assertEqual(overlap_count, 2)
        self.assertEqual([line.name for line in lines], ["Groceries"])
        self.assertEqual(lines[0].monthly_amount, 600.0)
        self.assertEqual(lines[0].yearly_amount, 7200.0)

    def test_all_overlapping_leaves_empty_budget_lines(self):
        lines, overlap_count = _build_budget_lines(
            self.budgets[:2], self.recurring_cats, exclude_overlapping=True
        )
        self.assertEqual(overlap_count, 2)
        self.assertEqual(lines, [])

    def test_no_overlapping_keeps_all_budgets(self):
        lines, overlap_count = _build_budget_lines(
            self.budgets, {uuid.uuid4()}, exclude_overlapping=True
        )
        self.assertEqual(overlap_count, 0)
        self.assertEqual(len(lines), 3)


if __name__ == "__main__":
    unittest.main()
