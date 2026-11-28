"""Website phone should be proposed on high-confidence matches when it differs."""

from __future__ import annotations

import unittest

from reconciliation import _apply_phone_update


class PhoneUpdateTests(unittest.TestCase):
    def test_proposes_different_website_phone(self) -> None:
        updates: dict = {}
        _apply_phone_update(
            updates,
            {"phone": "(814) 599-2533"},
            {"phone": "(517) 817-8191"},
        )
        self.assertEqual(updates["phone"], "(814) 599-2533")

    def test_skips_equivalent_phone(self) -> None:
        updates: dict = {}
        _apply_phone_update(
            updates,
            {"phone": "814-599-2533"},
            {"phone": "(814) 599-2533"},
        )
        self.assertEqual(updates, {})

    def test_skips_missing_or_short_phone(self) -> None:
        updates: dict = {}
        _apply_phone_update(updates, {"phone": ""}, {"phone": "555-0100"})
        self.assertEqual(updates, {})
        _apply_phone_update(updates, {"phone": "123"}, {"phone": "555-0100"})
        self.assertEqual(updates, {})


if __name__ == "__main__":
    unittest.main()
