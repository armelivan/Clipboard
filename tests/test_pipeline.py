"""Pipeline stages: scrape then match/propose; no CRM writes on incomplete scrape."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

from db.store import Database
from pipeline import run_pipeline
from scraper.extraction import FacilityRecord
from scraper.validation import ValidationReport


def _complete_outcome(
    records: Optional[list[FacilityRecord]] = None,
) -> MagicMock:
    outcome = MagicMock()
    outcome.run_id = "scrape-test"
    outcome.is_complete = True
    outcome.finished_at = datetime.now(timezone.utc)
    outcome.validation = ValidationReport(status="ok", incomplete=False)
    outcome.extraction_errors = []
    outcome.records = records or [
        FacilityRecord(
            name="Test Facility",
            street_address="1 Main St",
            city="Town",
            state="OH",
            zip="43000",
            care_offerings=["Assisted Living"],
            phone="555-0100",
            administrator=None,
            source_url="https://example.test/facilities/test",
            extraction_status="ok",
            missing_fields=[],
            anomalies=[],
            errors=[],
        )
    ]
    return outcome


def _incomplete_outcome() -> MagicMock:
    outcome = _complete_outcome()
    outcome.is_complete = False
    outcome.validation = ValidationReport(
        status="incomplete",
        incomplete=True,
        checks=[{"name": "discovery_error", "passed": False}],
    )
    outcome.extraction_errors = ["page failed"]
    return outcome


class PipelineStageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "pipeline.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    @patch("pipeline.run_reconciliation")
    @patch("pipeline.run_scrape")
    def test_successful_scrape_runs_reconciliation(
        self, mock_scrape: MagicMock, mock_reconcile: MagicMock
    ) -> None:
        mock_scrape.return_value = _complete_outcome()
        mock_reconcile.return_value = 0

        code = run_pipeline(db_path=self.db_path)

        self.assertEqual(code, 0)
        mock_reconcile.assert_called_once_with(db_path=self.db_path)

        db = Database(self.db_path)
        try:
            run_id = db.latest_successful_run_id()
            self.assertIsNotNone(run_id)
            row = db._conn.execute(
                "SELECT status, facility_count FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
            self.assertEqual(row["status"], "success")
            self.assertEqual(row["facility_count"], 1)
        finally:
            db.close()

    @patch("pipeline.run_reconciliation")
    @patch("pipeline.run_scrape")
    def test_incomplete_scrape_skips_reconciliation(
        self, mock_scrape: MagicMock, mock_reconcile: MagicMock
    ) -> None:
        mock_scrape.return_value = _incomplete_outcome()

        code = run_pipeline(db_path=self.db_path)

        self.assertEqual(code, 1)
        mock_reconcile.assert_not_called()

        db = Database(self.db_path)
        try:
            self.assertIsNone(db.latest_successful_run_id())
            row = db._conn.execute(
                "SELECT status FROM runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            self.assertEqual(row["status"], "failed")
        finally:
            db.close()

    @patch("pipeline.run_reconciliation")
    @patch("pipeline.run_scrape")
    def test_reconciliation_failure_keeps_successful_scrape(
        self, mock_scrape: MagicMock, mock_reconcile: MagicMock
    ) -> None:
        mock_scrape.return_value = _complete_outcome()
        mock_reconcile.side_effect = RuntimeError("CRM unavailable")

        code = run_pipeline(db_path=self.db_path)

        self.assertEqual(code, 1)
        db = Database(self.db_path)
        try:
            run_id = db.latest_successful_run_id()
            self.assertIsNotNone(run_id)
            row = db._conn.execute(
                "SELECT status, facility_count FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
            self.assertEqual(row["status"], "success")
            self.assertEqual(row["facility_count"], 1)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
