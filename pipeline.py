#!/usr/bin/env python3
"""Daily reconciliation pipeline entry point.

Stages (proposals only — no CRM writes):
  1. Scrape website facilities
  2. Persist a transactional facility snapshot for successful complete runs
  3. Match facilities against the CRM and generate / refresh proposals

Human approval + Apply remain outside this job (review UI / executor).
"""

from __future__ import annotations

import fcntl
import logging
import os
import sys
from pathlib import Path
from typing import Optional, TextIO

from dotenv import load_dotenv

from db.store import DEFAULT_DB_PATH, Database
from reconciliation import run_reconciliation
from scraper.runner import ROOT, ScrapeOutcome, run_scrape

LOCK_PATH = ROOT / "data" / "pipeline.lock"
LOG_DIR = ROOT / "data" / "logs"

# All facilities from the operator website share this expected CRM parent.
# Matching will compare this against each account's recorded parent.
DEFAULT_PARENT_NAME = "Bellhaven Senior Living"


class PipelineLockError(RuntimeError):
    """Raised when another pipeline process already holds the lock."""


class PipelineLock:
    """Exclusive file lock to prevent overlapping pipeline executions."""

    def __init__(self, path: Path = LOCK_PATH) -> None:
        self.path = path
        self._fh: Optional[TextIO] = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a+", encoding="utf-8")
        try:
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._fh.close()
            self._fh = None
            raise PipelineLockError(
                f"Pipeline already running (lock held: {self.path})"
            ) from exc
        self._fh.seek(0)
        self._fh.truncate()
        self._fh.write(f"pid={os.getpid()}\n")
        self._fh.flush()

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None

    def __enter__(self) -> "PipelineLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def _configure_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _error_message(outcome: ScrapeOutcome) -> str:
    parts: list[str] = []
    if outcome.validation.incomplete:
        parts.append(f"incomplete scrape (validation={outcome.validation.status})")
    extraction_errors = outcome.extraction_errors
    if extraction_errors:
        # Keep the DB field readable; full detail remains in JSON snapshots/logs.
        preview = "; ".join(extraction_errors[:5])
        if len(extraction_errors) > 5:
            preview += f"; …(+{len(extraction_errors) - 5} more)"
        parts.append(preview)
    anomalies = outcome.validation.anomalies
    if not parts and anomalies:
        parts.append(f"validation anomalies: {len(anomalies)}")
    return " | ".join(parts) if parts else "scrape failed"


def run_pipeline(db_path: Path = DEFAULT_DB_PATH) -> int:
    logger = logging.getLogger("pipeline")
    load_dotenv(ROOT / ".env")

    parent_name = os.getenv("EXPECTED_PARENT_NAME", DEFAULT_PARENT_NAME).strip()
    if not parent_name:
        raise ValueError("EXPECTED_PARENT_NAME must not be empty")

    db = Database(db_path)
    run_id: Optional[int] = None
    scrape_persisted = False

    try:
        run_id = db.start_run(parent_name=parent_name)
        logger.info(
            "Pipeline run started db_run_id=%s expected_parent=%s",
            run_id,
            parent_name,
        )

        outcome = run_scrape()
        logger.info(
            "Scrape finished run_id=%s facilities=%s complete=%s validation=%s",
            outcome.run_id,
            len(outcome.records),
            outcome.is_complete,
            outcome.validation.status,
        )

        if not outcome.is_complete:
            db.fail_run(
                run_id,
                error_message=_error_message(outcome),
                completed_at=outcome.finished_at,
                facility_count=len(outcome.records),
            )
            logger.error("Scrape incomplete; facility snapshots were not committed")
            return 1

        db.persist_successful_scrape(run_id, outcome)
        scrape_persisted = True
        logger.info(
            "Facility snapshot persisted for db_run_id=%s count=%s parent=%s",
            run_id,
            len(outcome.records),
            parent_name,
        )

        # Match + proposals only. CRM mutations stay behind human Apply.
        logger.info(
            "Starting match + proposal generation for db_run_id=%s (no CRM writes)",
            run_id,
        )
        try:
            run_reconciliation(db_path=db_path)
        except Exception:
            logger.exception(
                "Match/proposal stage failed after successful scrape "
                "(db_run_id=%s). Snapshots were kept; no CRM writes attempted.",
                run_id,
            )
            return 1

        logger.info("Pipeline completed successfully db_run_id=%s", run_id)
        return 0

    except Exception as exc:  # noqa: BLE001 - top-level pipeline guard
        logger.exception("Pipeline failed")
        if run_id is not None and not scrape_persisted:
            try:
                db.fail_run(run_id, error_message=str(exc), facility_count=None)
            except Exception:  # noqa: BLE001
                logger.exception("Could not mark run %s as failed", run_id)
        return 1
    finally:
        db.close()


def main() -> int:
    _configure_logging()
    logger = logging.getLogger("pipeline")

    try:
        with PipelineLock():
            return run_pipeline()
    except PipelineLockError as exc:
        logger.error("%s", exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
