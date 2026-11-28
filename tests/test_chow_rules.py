"""CHOW SOP: all four lifetime_revenue / outstanding_ar combinations."""

from __future__ import annotations

import unittest

from reconciliation import requires_chow


class ChowRuleMatrixTests(unittest.TestCase):
    def test_revenue_and_ar_requires_chow(self) -> None:
        self.assertTrue(
            requires_chow({"lifetime_revenue": 100, "outstanding_ar": 50})
        )

    def test_revenue_without_ar_is_direct_reparent(self) -> None:
        self.assertFalse(
            requires_chow({"lifetime_revenue": 100, "outstanding_ar": 0})
        )

    def test_ar_without_revenue_is_direct_reparent(self) -> None:
        self.assertFalse(
            requires_chow({"lifetime_revenue": 0, "outstanding_ar": 50})
        )

    def test_no_revenue_no_ar_is_direct_reparent(self) -> None:
        self.assertFalse(
            requires_chow({"lifetime_revenue": 0, "outstanding_ar": 0})
        )

    def test_string_and_missing_values(self) -> None:
        self.assertTrue(
            requires_chow({"lifetime_revenue": "51250", "outstanding_ar": "3800"})
        )
        self.assertFalse(requires_chow({}))
        self.assertFalse(
            requires_chow({"lifetime_revenue": None, "outstanding_ar": None})
        )


if __name__ == "__main__":
    unittest.main()
