"""SQLite helpers for creating runs and persisting facility snapshots."""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from db.schema import SCHEMA_SQL
from scraper.runner import ScrapeOutcome

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT / "data" / "reconciliation.db"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self.initialize()

    def initialize(self) -> None:
        self._conn.executescript(SCHEMA_SQL)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        """Apply additive migrations for databases created before parent_name existed."""
        columns = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(runs)").fetchall()
        }
        if "parent_name" not in columns:
            self._conn.execute("ALTER TABLE runs ADD COLUMN parent_name TEXT")
            logger.info("Migrated runs table: added parent_name")

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def start_run(
        self,
        started_at: Optional[datetime] = None,
        parent_name: Optional[str] = None,
    ) -> int:
        started = (started_at or datetime.now(timezone.utc)).isoformat()
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO runs (
                    started_at, completed_at, status, facility_count, error_message, parent_name
                )
                VALUES (?, NULL, 'running', NULL, NULL, ?)
                """,
                (started, parent_name),
            )
            run_id = int(cursor.lastrowid)
        logger.info(
            "Created run row id=%s status=running parent_name=%s",
            run_id,
            parent_name,
        )
        return run_id

    def fail_run(
        self,
        run_id: int,
        error_message: str,
        completed_at: Optional[datetime] = None,
        facility_count: Optional[int] = None,
    ) -> None:
        completed = (completed_at or datetime.now(timezone.utc)).isoformat()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE runs
                SET status = 'failed',
                    completed_at = ?,
                    facility_count = ?,
                    error_message = ?
                WHERE id = ?
                """,
                (completed, facility_count, error_message, run_id),
            )
        logger.warning("Marked run id=%s as failed: %s", run_id, error_message)

    def persist_successful_scrape(self, run_id: int, outcome: ScrapeOutcome) -> None:
        """Atomically store facility snapshots and mark the run successful.

        Incomplete scrapes must not call this method — use fail_run instead so
        partial batches are never eligible for reconciliation.
        """
        if not outcome.is_complete:
            raise ValueError("Refusing to persist incomplete scrape as successful")

        scraped_at = outcome.finished_at.isoformat()
        rows = [
            (
                run_id,
                record.name,
                record.street_address,
                record.city,
                record.state,
                record.zip,
                json.dumps(record.care_offerings, ensure_ascii=False),
                record.phone,
                record.administrator,
                record.source_url,
                scraped_at,
            )
            for record in outcome.records
        ]

        with self.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO facility_snapshots (
                    run_id, name, street, city, state, zip,
                    care_offerings, phone, administrator, source_url, scraped_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.execute(
                """
                UPDATE runs
                SET status = 'success',
                    completed_at = ?,
                    facility_count = ?,
                    error_message = NULL
                WHERE id = ?
                """,
                (scraped_at, len(rows), run_id),
            )

        logger.info(
            "Persisted %s facility snapshots for run id=%s (status=success, parent_name unchanged)",
            len(rows),
            run_id,
        )

    def count_runs(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()
        return int(row["n"])

    def count_facility_snapshots(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM facility_snapshots").fetchone()
        return int(row["n"])

    def list_runs(self) -> list[sqlite3.Row]:
        return list(
            self._conn.execute(
                """
                SELECT id, started_at, completed_at, status, facility_count,
                       error_message, parent_name
                FROM runs
                ORDER BY id ASC
                """
            )
        )

    def latest_successful_run_id(self) -> Optional[int]:
        row = self._conn.execute(
            """
            SELECT id FROM runs
            WHERE status = 'success'
            ORDER BY completed_at DESC, id DESC
            LIMIT 1
            """
        ).fetchone()
        return int(row["id"]) if row else None

    def facility_snapshots_for_run(self, run_id: int) -> list[sqlite3.Row]:
        return list(
            self._conn.execute(
                """
                SELECT id, run_id, name, street, city, state, zip, care_offerings,
                       phone, administrator, source_url, scraped_at
                FROM facility_snapshots
                WHERE run_id = ?
                ORDER BY source_url ASC
                """,
                (run_id,),
            )
        )

    def get_proposal_by_fingerprint(self, fingerprint: str) -> Optional[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM proposals WHERE fingerprint = ?",
            (fingerprint,),
        ).fetchone()

    def list_proposals(
        self,
        *,
        review_status: Optional[str] = None,
    ) -> list[sqlite3.Row]:
        if review_status:
            return list(
                self._conn.execute(
                    """
                    SELECT * FROM proposals
                    WHERE review_status = ?
                    ORDER BY id ASC
                    """,
                    (review_status,),
                )
            )
        return list(
            self._conn.execute("SELECT * FROM proposals ORDER BY id ASC")
        )

    def list_open_proposals(self) -> list[sqlite3.Row]:
        return list(
            self._conn.execute(
                """
                SELECT * FROM proposals
                WHERE review_status IN ('pending', 'approved')
                  AND execution_status IN ('not_executed', 'in_progress', 'partial', 'failed')
                """
            )
        )

    def insert_proposal(self, proposal: dict) -> tuple[str, Optional[int]]:
        """Insert a proposal if fingerprint is new.

        Returns (outcome, proposal_id) where outcome is:
        - inserted
        - skipped_existing_pending
        - skipped_already_decided
        - skipped_conflict
        """
        fingerprint = proposal["fingerprint"]
        existing = self.get_proposal_by_fingerprint(fingerprint)
        if existing is not None:
            if existing["review_status"] == "pending":
                return "skipped_existing_pending", int(existing["id"])
            return "skipped_already_decided", int(existing["id"])

        account_ids = list(proposal.get("account_ids") or [])
        action = proposal["action_type"]
        changes = proposal.get("proposed_changes") or {}
        primary_ids = set(_primary_account_ids(action, account_ids, changes))

        for row in self.list_open_proposals():
            if row["fingerprint"] == fingerprint:
                continue
            try:
                other_accounts = json.loads(row["account_ids"] or "[]")
                other_changes = json.loads(row["proposed_changes"] or "{}")
            except json.JSONDecodeError:
                other_accounts, other_changes = [], {}
            other_primary = set(
                _primary_account_ids(row["action_type"], other_accounts, other_changes)
            )
            overlap = primary_ids & other_primary
            if overlap and _actions_conflict(action, row["action_type"]):
                return "skipped_conflict", int(row["id"])

        now = utc_now_iso()
        with self.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO proposals (
                    fingerprint, action_type, account_ids, current_values,
                    proposed_changes, website_evidence, source_url, match_rationale,
                    financial_implications, review_status, execution_status,
                    created_at, updated_at, match_run_id, decision_at,
                    decision_note, execution_detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'not_executed',
                          ?, ?, ?, NULL, NULL, NULL)
                """,
                (
                    fingerprint,
                    proposal["action_type"],
                    json.dumps(account_ids, ensure_ascii=False, sort_keys=True),
                    json.dumps(proposal.get("current_values") or {}, ensure_ascii=False, sort_keys=True),
                    json.dumps(proposal.get("proposed_changes") or {}, ensure_ascii=False, sort_keys=True),
                    json.dumps(proposal.get("website_evidence") or {}, ensure_ascii=False, sort_keys=True),
                    proposal.get("source_url"),
                    proposal.get("match_rationale") or "",
                    json.dumps(
                        proposal.get("financial_implications"),
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                    if proposal.get("financial_implications") is not None
                    else None,
                    now,
                    now,
                    proposal.get("match_run_id"),
                ),
            )
            return "inserted", int(cursor.lastrowid)

    def get_proposal(self, proposal_id: int) -> Optional[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM proposals WHERE id = ?",
            (proposal_id,),
        ).fetchone()

    def proposal_counts(self) -> dict[str, int]:
        rows = self._conn.execute(
            """
            SELECT review_status, execution_status, COUNT(*) AS n
            FROM proposals
            GROUP BY review_status, execution_status
            """
        ).fetchall()
        counts = {
            "pending": 0,
            "approved": 0,
            "rejected": 0,
            "failed": 0,
            "succeeded": 0,
            "partial": 0,
            "total": 0,
        }
        for row in rows:
            n = int(row["n"])
            counts["total"] += n
            review = row["review_status"]
            execution = row["execution_status"]
            if review in counts:
                counts[review] += n
            if execution in {"failed", "succeeded", "partial"}:
                counts[execution] += n
        return counts

    def set_review_decision(
        self,
        proposal_id: int,
        review_status: str,
        *,
        decision_note: Optional[str] = None,
    ) -> None:
        if review_status not in {"pending", "approved", "rejected"}:
            raise ValueError(f"Invalid review_status: {review_status}")
        row = self.get_proposal(proposal_id)
        if row is None:
            raise ValueError(f"Proposal {proposal_id} not found")
        if row["execution_status"] == "succeeded":
            raise ValueError("Cannot change review status after successful execution")
        if review_status in {"approved", "rejected"} and row["review_status"] != "pending":
            raise ValueError(
                f"Proposal {proposal_id} is {row['review_status']}, not pending"
            )
        now = utc_now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE proposals
                SET review_status = ?,
                    decision_at = ?,
                    decision_note = ?,
                    updated_at = ?,
                    execution_status = CASE
                        WHEN ? = 'pending' THEN 'not_executed'
                        ELSE execution_status
                    END
                WHERE id = ?
                """,
                (
                    review_status,
                    now if review_status != "pending" else row["decision_at"],
                    decision_note,
                    now,
                    review_status,
                    proposal_id,
                ),
            )

    def set_execution_status(
        self,
        proposal_id: int,
        execution_status: str,
        *,
        execution_detail: Optional[dict | list | str] = None,
    ) -> None:
        if execution_status not in {
            "not_executed",
            "in_progress",
            "succeeded",
            "failed",
            "partial",
        }:
            raise ValueError(f"Invalid execution_status: {execution_status}")
        detail_json = None
        if execution_detail is not None:
            detail_json = (
                execution_detail
                if isinstance(execution_detail, str)
                else json.dumps(execution_detail, ensure_ascii=False, sort_keys=True)
            )
        now = utc_now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE proposals
                SET execution_status = ?,
                    execution_detail = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (execution_status, detail_json, now, proposal_id),
            )

    def invalidate_proposal(self, proposal_id: int, reason: str) -> None:
        """Return an approved proposal to pending after stale CRM detection."""
        now = utc_now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE proposals
                SET review_status = 'pending',
                    execution_status = 'not_executed',
                    decision_at = ?,
                    decision_note = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, reason, now, proposal_id),
            )


def _primary_account_ids(
    action_type: str,
    account_ids: list[str],
    proposed_changes: dict,
) -> list[str]:
    """Accounts whose open mutation would conflict with another proposal.

    For mark_duplicate, only the loser (account being inactivated) is primary.
    The survivor may still receive a concurrent name/parent update.
    """
    if action_type == "create_account":
        return []
    if action_type == "mark_duplicate":
        update = (proposed_changes or {}).get("update_account") or {}
        loser = update.get("account_id")
        return [loser] if loser else list(account_ids[:1])
    if action_type in {"update_account", "reparent_account", "chow_create_and_link", "needs_review"}:
        update = (proposed_changes or {}).get("update_account") or {}
        if update.get("account_id"):
            return [update["account_id"]]
        return list(account_ids)
    return list(account_ids)


def _actions_conflict(action_a: str, action_b: str) -> bool:
    """Return True when two open proposals on the same primary account conflict."""
    if action_a == "create_account" or action_b == "create_account":
        return False
    if action_a == "mark_duplicate" and action_b == "mark_duplicate":
        return True  # same loser twice
    reviewish = {"needs_review", "manual_investigation"}
    mutating = {
        "update_account",
        "reparent_account",
        "chow_create_and_link",
        "mark_duplicate",
    }
    if action_a in reviewish and action_b in reviewish:
        return True
    if action_a in mutating and action_b in mutating:
        return True
    if action_a in reviewish and action_b in mutating:
        return True
    if action_b in reviewish and action_a in mutating:
        return True
    return False
