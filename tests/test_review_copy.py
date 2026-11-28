"""Human-readable change lines should omit no-op field updates."""

from __future__ import annotations

import unittest

from review_copy import human_change_lines


class ReviewCopyTests(unittest.TestCase):
    def test_skips_identical_address_parts(self) -> None:
        lines = human_change_lines(
            "update_account",
            {
                "update_account": {
                    "account_id": "ACC1",
                    "fields": {
                        "billing_street": "3156 W Prospect Rd",
                        "billing_city": "Ashtabula",
                        "billing_state": "OH",
                        "billing_zip": "44004",
                    },
                }
            },
            {
                "billing_street": "PO Box 517",
                "billing_city": "Ashtabula",
                "billing_state": "OH",
                "billing_zip": "44004",
            },
        )
        self.assertEqual(len(lines), 1)
        self.assertIn("billing street", lines[0])
        self.assertIn("3156 W Prospect Rd", lines[0])
        self.assertNotIn("Ashtabula to Ashtabula", " ".join(lines))


if __name__ == "__main__":
    unittest.main()
