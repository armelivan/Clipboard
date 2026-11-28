"""Thin FastAPI layer for the TypeScript review board."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Literal, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from db.store import DEFAULT_DB_PATH, Database
from executor import ProposalExecutor
from review_copy import (
    action_meta,
    facility_name,
    human_change_lines,
    workflow_column,
)

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

logger = logging.getLogger(__name__)

app = FastAPI(title="Bellhaven Review API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _money(value: Any) -> Optional[float]:
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def serialize_proposal(row) -> dict[str, Any]:
    website = _loads(row["website_evidence"], {})
    current = _loads(row["current_values"], {})
    if not isinstance(current, dict):
        current = {}
    changes = _loads(row["proposed_changes"], {})
    financial = _loads(row["financial_implications"], None)
    detail = _loads(row["execution_detail"], {})
    account_ids = _loads(row["account_ids"], [])
    meta = action_meta(row["action_type"])
    column = workflow_column(row["review_status"], row["execution_status"])

    lifetime = None
    ar = None
    if isinstance(financial, dict):
        lifetime = _money(
            financial.get("lifetime_revenue", financial.get("loser_lifetime_revenue"))
        )
        ar = _money(
            financial.get("outstanding_ar", financial.get("loser_outstanding_ar"))
        )

    return {
        "id": int(row["id"]),
        "action_type": row["action_type"],
        "action_label": meta["label"],
        "action_verb": meta["verb"],
        "action_blurb": meta["blurb"],
        "facility_name": facility_name(website, current, int(row["id"])),
        "review_status": row["review_status"],
        "execution_status": row["execution_status"],
        "workflow_column": column,
        "account_ids": account_ids,
        "source_url": row["source_url"] or website.get("source_url"),
        "match_rationale": row["match_rationale"],
        "decision_note": row["decision_note"],
        "fingerprint": row["fingerprint"],
        "match_run_id": row["match_run_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "website_evidence": website,
        "current_values": current,
        "proposed_changes": changes,
        "change_lines": human_change_lines(row["action_type"], changes, current),
        "financial_implications": financial,
        "lifetime_revenue": lifetime,
        "outstanding_ar": ar,
        "execution_detail": detail,
    }


def get_db() -> Database:
    return Database(DEFAULT_DB_PATH)


class BulkRequest(BaseModel):
    ids: list[int] = Field(min_length=1)
    decision: Literal["approve", "reject", "apply"]


class DecisionRequest(BaseModel):
    note: str = ""


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/proposals")
def list_proposals(
    action_type: Optional[str] = None,
    workflow_column: Optional[str] = None,
    q: Optional[str] = None,
) -> dict[str, Any]:
    db = get_db()
    try:
        rows = db.list_proposals()
        items = [serialize_proposal(row) for row in rows]
        if action_type:
            items = [p for p in items if p["action_type"] == action_type]
        if workflow_column:
            items = [p for p in items if p["workflow_column"] == workflow_column]
        if q:
            needle = q.casefold().strip()
            items = [p for p in items if needle in p["facility_name"].casefold()]

        counts = {
            "total": len(items),
            "needs_decision": 0,
            "approved": 0,
            "applied": 0,
            "rejected": 0,
            "needs_attention": 0,
        }
        for item in items:
            counts[item["workflow_column"]] = counts.get(item["workflow_column"], 0) + 1

        return {"summary": counts, "proposals": items}
    finally:
        db.close()


@app.get("/api/proposals/{proposal_id}")
def get_proposal(proposal_id: int) -> dict[str, Any]:
    db = get_db()
    try:
        row = db.get_proposal(proposal_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Proposal not found")
        return serialize_proposal(row)
    finally:
        db.close()


@app.post("/api/proposals/{proposal_id}/approve")
def approve_proposal(proposal_id: int, body: DecisionRequest | None = None) -> dict[str, Any]:
    db = get_db()
    executor = ProposalExecutor(db=db)
    try:
        note = (body.note if body else "") or "Approved in review board"
        executor.approve(proposal_id, note=note)
        row = db.get_proposal(proposal_id)
        return {"ok": True, "proposal": serialize_proposal(row)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        db.close()


@app.post("/api/proposals/{proposal_id}/reject")
def reject_proposal(proposal_id: int, body: DecisionRequest | None = None) -> dict[str, Any]:
    db = get_db()
    executor = ProposalExecutor(db=db)
    try:
        note = (body.note if body else "") or "Rejected in review board"
        executor.reject(proposal_id, note=note)
        row = db.get_proposal(proposal_id)
        return {"ok": True, "proposal": serialize_proposal(row)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        db.close()


@app.post("/api/proposals/{proposal_id}/apply")
def apply_proposal(proposal_id: int) -> dict[str, Any]:
    db = get_db()
    executor = ProposalExecutor(db=db)
    try:
        result = executor.execute(proposal_id)
        row = db.get_proposal(proposal_id)
        return {
            "ok": result.ok,
            "status": result.status,
            "message": result.message,
            "detail": result.detail,
            "proposal": serialize_proposal(row) if row else None,
        }
    finally:
        db.close()


@app.post("/api/proposals/bulk")
def bulk_decision(body: BulkRequest) -> dict[str, Any]:
    db = get_db()
    executor = ProposalExecutor(db=db)
    results: list[dict[str, Any]] = []
    try:
        for proposal_id in body.ids:
            try:
                if body.decision == "approve":
                    executor.approve(proposal_id, note="Bulk approved in review board")
                    row = db.get_proposal(proposal_id)
                    results.append(
                        {
                            "id": proposal_id,
                            "ok": True,
                            "status": "approved",
                            "message": "Approved",
                            "proposal": serialize_proposal(row) if row else None,
                        }
                    )
                elif body.decision == "reject":
                    executor.reject(proposal_id, note="Bulk rejected in review board")
                    row = db.get_proposal(proposal_id)
                    results.append(
                        {
                            "id": proposal_id,
                            "ok": True,
                            "status": "rejected",
                            "message": "Rejected",
                            "proposal": serialize_proposal(row) if row else None,
                        }
                    )
                else:
                    row = db.get_proposal(proposal_id)
                    if row is None:
                        results.append(
                            {
                                "id": proposal_id,
                                "ok": False,
                                "status": "missing",
                                "message": "Proposal not found",
                            }
                        )
                        continue
                    if row["review_status"] != "approved":
                        results.append(
                            {
                                "id": proposal_id,
                                "ok": False,
                                "status": "skipped",
                                "message": "Not approved; skipped apply",
                                "proposal": serialize_proposal(row),
                            }
                        )
                        continue
                    result = executor.execute(proposal_id)
                    row = db.get_proposal(proposal_id)
                    results.append(
                        {
                            "id": proposal_id,
                            "ok": result.ok,
                            "status": result.status,
                            "message": result.message,
                            "detail": result.detail,
                            "proposal": serialize_proposal(row) if row else None,
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                logger.exception("Bulk %s failed for %s", body.decision, proposal_id)
                results.append(
                    {
                        "id": proposal_id,
                        "ok": False,
                        "status": "error",
                        "message": str(exc),
                    }
                )
        return {
            "decision": body.decision,
            "results": results,
            "ok_count": sum(1 for r in results if r.get("ok")),
            "fail_count": sum(1 for r in results if not r.get("ok")),
        }
    finally:
        db.close()
