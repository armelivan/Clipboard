"""Mocked tests for proposal approval, rejection, execution safety and CHOW."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from db.store import Database
from executor import ProposalExecutor


def _seed_proposal(db: Database, **overrides) -> int:
    base = {
        "fingerprint": overrides.pop("fingerprint", "fp-test-1"),
        "action_type": "update_account",
        "account_ids": ["ACC1"],
        "current_values": {
            "account_id": "ACC1",
            "name": "Old Name",
            "parent_id": "PARENT_OTHER",
            "lifetime_revenue": 0,
            "outstanding_ar": 0,
            "status": "Active",
            "billing_street": "1 Main St",
            "billing_city": "Town",
            "billing_state": "OH",
            "billing_zip": "43000",
            "phone": "",
            "duplicate_of_account": "",
            "chow_current_account": "",
            "note": "",
            "care_type": "Assisted Living",
            "parent_name": "Other",
        },
        "proposed_changes": {
            "update_account": {
                "account_id": "ACC1",
                "fields": {"name": "New Name"},
            }
        },
        "website_evidence": {"name": "New Name", "source_url": "https://example.test/x"},
        "source_url": "https://example.test/x",
        "match_rationale": "test",
        "financial_implications": {"lifetime_revenue": 0, "outstanding_ar": 0},
        "match_run_id": 1,
    }
    base.update(overrides)
    outcome, proposal_id = db.insert_proposal(base)
    assert outcome == "inserted"
    assert proposal_id is not None
    return proposal_id


class ExecutorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"
        self.db = Database(self.db_path)
        self.client = MagicMock()
        self.executor = ProposalExecutor(db=self.db, client=self.client)

    def tearDown(self) -> None:
        self.executor.close()
        self.db.close()
        self.tmp.cleanup()

    def test_approve_and_reject(self) -> None:
        pid = _seed_proposal(self.db, fingerprint="fp-approve")
        self.executor.approve(pid, note="ok")
        row = self.db.get_proposal(pid)
        self.assertEqual(row["review_status"], "approved")

        pid2 = _seed_proposal(
            self.db,
            fingerprint="fp-reject",
            account_ids=["ACC_REJECT"],
            current_values={
                "account_id": "ACC_REJECT",
                "name": "Old Name",
                "parent_id": "PARENT_OTHER",
                "lifetime_revenue": 0,
                "outstanding_ar": 0,
                "status": "Active",
                "billing_street": "1 Main St",
                "billing_city": "Town",
                "billing_state": "OH",
                "billing_zip": "43000",
                "phone": "",
                "duplicate_of_account": "",
                "chow_current_account": "",
                "note": "",
                "care_type": "Assisted Living",
                "parent_name": "Other",
            },
            proposed_changes={
                "update_account": {
                    "account_id": "ACC_REJECT",
                    "fields": {"name": "New Name"},
                }
            },
        )
        self.executor.reject(pid2, note="nope")
        row2 = self.db.get_proposal(pid2)
        self.assertEqual(row2["review_status"], "rejected")
        self.client.update_account.assert_not_called()
        self.client.create_account.assert_not_called()

    def test_refuse_execute_without_approval(self) -> None:
        pid = _seed_proposal(self.db, fingerprint="fp-no-approval")
        result = self.executor.execute(pid)
        self.assertEqual(result.status, "failed")
        self.assertIn("review_status=pending", result.message)
        self.client.update_account.assert_not_called()

    def test_update_execution_success(self) -> None:
        pid = _seed_proposal(self.db, fingerprint="fp-update")
        self.executor.approve(pid)
        self.client.get_account.return_value = {
            "account_id": "ACC1",
            "name": "Old Name",
            "parent_id": "PARENT_OTHER",
            "lifetime_revenue": 0,
            "outstanding_ar": 0,
            "status": "Active",
            "billing_street": "1 Main St",
            "billing_city": "Town",
            "billing_state": "OH",
            "billing_zip": "43000",
            "phone": "",
            "duplicate_of_account": "",
            "chow_current_account": "",
            "note": "",
        }
        self.client.update_account.return_value = {"account_id": "ACC1", "name": "New Name"}
        result = self.executor.execute(pid)
        self.assertEqual(result.status, "succeeded")
        self.client.update_account.assert_called_once_with("ACC1", {"name": "New Name"})
        row = self.db.get_proposal(pid)
        self.assertEqual(row["execution_status"], "succeeded")

    def test_stale_proposal_invalidates(self) -> None:
        pid = _seed_proposal(self.db, fingerprint="fp-stale")
        self.executor.approve(pid)
        self.client.get_account.return_value = {
            "account_id": "ACC1",
            "name": "Unexpected Rename",
            "parent_id": "PARENT_OTHER",
            "lifetime_revenue": 0,
            "outstanding_ar": 0,
            "status": "Active",
            "billing_street": "1 Main St",
            "billing_city": "Town",
            "billing_state": "OH",
            "billing_zip": "43000",
            "phone": "",
            "duplicate_of_account": "",
            "chow_current_account": "",
            "note": "",
        }
        result = self.executor.execute(pid)
        self.assertEqual(result.status, "failed")
        self.assertIn("Invalidated", result.message)
        row = self.db.get_proposal(pid)
        self.assertEqual(row["review_status"], "pending")
        self.assertEqual(row["execution_status"], "not_executed")
        self.client.update_account.assert_not_called()

    def test_repeat_execution_skipped(self) -> None:
        pid = _seed_proposal(self.db, fingerprint="fp-repeat")
        self.executor.approve(pid)
        live = {
            "account_id": "ACC1",
            "name": "Old Name",
            "parent_id": "PARENT_OTHER",
            "lifetime_revenue": 0,
            "outstanding_ar": 0,
            "status": "Active",
            "billing_street": "1 Main St",
            "billing_city": "Town",
            "billing_state": "OH",
            "billing_zip": "43000",
            "phone": "",
            "duplicate_of_account": "",
            "chow_current_account": "",
            "note": "",
        }
        self.client.get_account.return_value = live
        self.client.update_account.return_value = {"account_id": "ACC1", "name": "New Name"}
        first = self.executor.execute(pid)
        second = self.executor.execute(pid)
        self.assertEqual(first.status, "succeeded")
        self.assertEqual(second.status, "succeeded")
        self.assertIn("Already executed", second.message)
        self.assertEqual(self.client.update_account.call_count, 1)

    def test_mark_duplicate(self) -> None:
        pid = _seed_proposal(
            self.db,
            fingerprint="fp-dup",
            action_type="mark_duplicate",
            account_ids=["LOSER", "SURVIVOR"],
            current_values={
                "account_id": "LOSER",
                "name": "Loser",
                "parent_id": "P1",
                "lifetime_revenue": 0,
                "outstanding_ar": 0,
                "status": "Active",
                "billing_street": "9 Oak",
                "billing_city": "X",
                "billing_state": "OH",
                "billing_zip": "1",
                "phone": "",
                "duplicate_of_account": "",
                "chow_current_account": "",
                "note": "",
                "care_type": "",
                "parent_name": "",
            },
            proposed_changes={
                "update_account": {
                    "account_id": "LOSER",
                    "fields": {"status": "Inactive", "duplicate_of_account": "SURVIVOR"},
                },
                "survivor_account_id": "SURVIVOR",
            },
        )
        self.executor.approve(pid)
        self.client.get_account.return_value = {
            "account_id": "LOSER",
            "name": "Loser",
            "parent_id": "P1",
            "lifetime_revenue": 0,
            "outstanding_ar": 0,
            "status": "Active",
            "billing_street": "9 Oak",
            "billing_city": "X",
            "billing_state": "OH",
            "billing_zip": "1",
            "phone": "",
            "duplicate_of_account": "",
            "chow_current_account": "",
            "note": "",
        }
        self.client.update_account.return_value = {"account_id": "LOSER", "status": "Inactive"}
        result = self.executor.execute(pid)
        self.assertEqual(result.status, "succeeded")
        self.client.update_account.assert_called_once_with(
            "LOSER",
            {"status": "Inactive", "duplicate_of_account": "SURVIVOR"},
        )

    def test_chow_happy_path(self) -> None:
        old = {
            "account_id": "OLD1",
            "name": "Bellhaven of Marietta",
            "parent_id": "CEDAR",
            "lifetime_revenue": 51250,
            "outstanding_ar": 3800,
            "status": "Active",
            "billing_street": "805 Colegate Dr",
            "billing_city": "Marietta",
            "billing_state": "OH",
            "billing_zip": "45750",
            "phone": "1",
            "duplicate_of_account": "",
            "chow_current_account": "",
            "note": "",
            "care_type": "Skilled Nursing",
            "parent_name": "Cedar",
        }
        pid = _seed_proposal(
            self.db,
            fingerprint="fp-chow",
            action_type="chow_create_and_link",
            account_ids=["OLD1"],
            current_values=old,
            proposed_changes={
                "steps": [
                    {
                        "op": "create_account",
                        "payload": {
                            "name": "Bellhaven of Marietta",
                            "parent_id": "BH",
                            "billing_street": "805 Colegate Dr",
                            "billing_city": "Marietta",
                            "billing_state": "OH",
                            "billing_zip": "45750",
                            "status": "Active",
                        },
                    },
                    {
                        "op": "update_account",
                        "account_id": "OLD1",
                        "payload": {"chow_current_account": "{{created_account_id}}"},
                        "preserve_all_other_fields": True,
                    },
                ]
            },
            financial_implications={
                "lifetime_revenue": 51250,
                "outstanding_ar": 3800,
                "rule": "chow",
            },
        )
        self.executor.approve(pid)
        self.client.get_account.side_effect = [
            dict(old),  # stale/finance check
            dict(old),  # before link
        ]
        self.client.create_account.return_value = {"account_id": "NEW1", "name": old["name"]}
        self.client.update_account.return_value = {
            "account_id": "OLD1",
            "chow_current_account": "NEW1",
        }
        result = self.executor.execute(pid)
        self.assertEqual(result.status, "succeeded")
        self.client.create_account.assert_called_once()
        self.client.update_account.assert_called_once_with(
            "OLD1", {"chow_current_account": "NEW1"}
        )
        # Ensure CHOW link does not send unrelated field updates.
        written = self.client.update_account.call_args.args[1]
        self.assertEqual(set(written.keys()), {"chow_current_account"})

    def test_chow_partial_retry_does_not_recreate(self) -> None:
        old = {
            "account_id": "OLD2",
            "name": "Bellhaven of Tiffin",
            "parent_id": "CEDAR",
            "lifetime_revenue": 84000,
            "outstanding_ar": 12400,
            "status": "Active",
            "billing_street": "45 St Lawrence Dr",
            "billing_city": "Tiffin",
            "billing_state": "OH",
            "billing_zip": "44883",
            "phone": "1",
            "duplicate_of_account": "",
            "chow_current_account": "",
            "note": "",
            "care_type": "Skilled Nursing",
            "parent_name": "Cedar",
        }
        pid = _seed_proposal(
            self.db,
            fingerprint="fp-chow-partial",
            action_type="chow_create_and_link",
            account_ids=["OLD2"],
            current_values=old,
            proposed_changes={
                "steps": [
                    {
                        "op": "create_account",
                        "payload": {
                            "name": "Bellhaven of Tiffin",
                            "parent_id": "BH",
                            "billing_street": "45 St Lawrence Dr",
                            "billing_city": "Tiffin",
                            "billing_state": "OH",
                            "billing_zip": "44883",
                            "status": "Active",
                        },
                    },
                    {
                        "op": "update_account",
                        "account_id": "OLD2",
                        "payload": {"chow_current_account": "{{created_account_id}}"},
                    },
                ]
            },
        )
        self.executor.approve(pid)

        # First attempt: create succeeds, link fails.
        self.client.get_account.side_effect = [dict(old), dict(old)]
        self.client.create_account.return_value = {"account_id": "NEW2"}
        self.client.update_account.side_effect = RuntimeError("link failed")
        first = self.executor.execute(pid)
        self.assertEqual(first.status, "partial")
        self.assertEqual(self.client.create_account.call_count, 1)

        # Retry: should reuse created id and only link.
        self.client.get_account.side_effect = [dict(old), dict(old)]
        self.client.update_account.side_effect = None
        self.client.update_account.return_value = {
            "account_id": "OLD2",
            "chow_current_account": "NEW2",
        }
        second = self.executor.execute(pid)
        self.assertEqual(second.status, "succeeded")
        self.assertEqual(self.client.create_account.call_count, 1)
        self.client.update_account.assert_called_with(
            "OLD2", {"chow_current_account": "NEW2"}
        )

    def test_reparent_invalidated_when_finances_require_chow(self) -> None:
        pid = _seed_proposal(
            self.db,
            fingerprint="fp-reparent-chow",
            action_type="reparent_account",
            proposed_changes={
                "update_account": {
                    "account_id": "ACC1",
                    "fields": {"parent_id": "BH"},
                }
            },
            current_values={
                "account_id": "ACC1",
                "name": "X",
                "parent_id": "OTHER",
                "lifetime_revenue": 100,
                "outstanding_ar": 0,
                "status": "Active",
                "billing_street": "1",
                "billing_city": "A",
                "billing_state": "OH",
                "billing_zip": "1",
                "phone": "",
                "duplicate_of_account": "",
                "chow_current_account": "",
                "note": "",
                "care_type": "",
                "parent_name": "",
            },
        )
        self.executor.approve(pid)
        self.client.get_account.return_value = {
            "account_id": "ACC1",
            "name": "X",
            "parent_id": "OTHER",
            "lifetime_revenue": 100,
            "outstanding_ar": 50,  # now requires CHOW
            "status": "Active",
            "billing_street": "1",
            "billing_city": "A",
            "billing_state": "OH",
            "billing_zip": "1",
            "phone": "",
            "duplicate_of_account": "",
            "chow_current_account": "",
            "note": "",
        }
        result = self.executor.execute(pid)
        self.assertEqual(result.status, "failed")
        self.assertIn("requires CHOW", result.message)
        self.client.update_account.assert_not_called()


if __name__ == "__main__":
    unittest.main()
