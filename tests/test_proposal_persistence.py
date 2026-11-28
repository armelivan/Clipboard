"""Rerun safety: unchanged decided proposals are not re-inserted."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from db.store import Database


def _proposal(**overrides):
    base = {
        "fingerprint": "fp-stable-1",
        "action_type": "update_account",
        "account_ids": ["ACC1"],
        "current_values": {"account_id": "ACC1", "name": "Old"},
        "proposed_changes": {
            "update_account": {"account_id": "ACC1", "fields": {"name": "New"}}
        },
        "website_evidence": {"name": "New"},
        "source_url": "https://example.test/x",
        "match_rationale": "test",
        "financial_implications": None,
        "match_run_id": 1,
    }
    base.update(overrides)
    return base


class ProposalPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.db")

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def test_pending_fingerprint_is_skipped_on_rerun(self) -> None:
        outcome1, pid = self.db.insert_proposal(_proposal())
        self.assertEqual(outcome1, "inserted")
        outcome2, pid2 = self.db.insert_proposal(_proposal())
        self.assertEqual(outcome2, "skipped_existing_pending")
        self.assertEqual(pid2, pid)

    def test_rejected_fingerprint_is_not_reproposed(self) -> None:
        _, pid = self.db.insert_proposal(_proposal(fingerprint="fp-rejected"))
        self.db.set_review_decision(pid, "rejected", decision_note="not needed")
        outcome, again = self.db.insert_proposal(_proposal(fingerprint="fp-rejected"))
        self.assertEqual(outcome, "skipped_already_decided")
        self.assertEqual(again, pid)

    def test_approved_fingerprint_is_not_reproposed(self) -> None:
        _, pid = self.db.insert_proposal(_proposal(fingerprint="fp-approved"))
        self.db.set_review_decision(pid, "approved")
        outcome, again = self.db.insert_proposal(_proposal(fingerprint="fp-approved"))
        self.assertEqual(outcome, "skipped_already_decided")
        self.assertEqual(again, pid)

    def test_materially_different_action_inserts_new_proposal(self) -> None:
        self.db.insert_proposal(_proposal(fingerprint="fp-a", account_ids=["ACC1"]))
        outcome, pid = self.db.insert_proposal(
            _proposal(
                fingerprint="fp-b",
                account_ids=["ACC2"],
                proposed_changes={
                    "update_account": {
                        "account_id": "ACC2",
                        "fields": {"name": "Different"},
                    }
                },
            )
        )
        self.assertEqual(outcome, "inserted")
        self.assertIsNotNone(pid)


if __name__ == "__main__":
    unittest.main()
