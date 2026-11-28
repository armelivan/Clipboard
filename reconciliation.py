"""Business rules and proposal generation (no CRM writes)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv

from db.store import DEFAULT_DB_PATH, Database
from matcher import (
    IDENTITY_SELECT_MIN,
    FacilityMatchResult,
    MatchReport,
    normalize_name,
    normalize_phone,
    normalize_street,
    normalize_text,
    normalize_zip,
    run_matching,
)

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent

ACTION_UPDATE_ACCOUNT = "update_account"
ACTION_REPARENT = "reparent_account"
ACTION_CHOW = "chow_create_and_link"
ACTION_CREATE = "create_account"
ACTION_MARK_DUPLICATE = "mark_duplicate"
ACTION_NEEDS_REVIEW = "needs_review"
ACTION_MANUAL = "manual_investigation"

# Website care labels → CRM care_type vocabulary. Unknown labels stay blank.
_WEBSITE_CARE_TO_CRM = {
    "assisted living": "Assisted Living",
    "memory care": "Memory Care",
    "memory support": "Memory Care",
    "skilled nursing": "Skilled Nursing",
    "short-term rehabilitation & nursing": "Skilled Nursing",
    "short term rehabilitation & nursing": "Skilled Nursing",
}


@dataclass
class ProposalDraft:
    action_type: str
    account_ids: list[str]
    current_values: dict[str, Any]
    proposed_changes: dict[str, Any]
    website_evidence: dict[str, Any]
    source_url: Optional[str]
    match_rationale: str
    financial_implications: Optional[dict[str, Any]] = None
    match_run_id: Optional[int] = None
    questionable: bool = False
    question_notes: list[str] = field(default_factory=list)

    def fingerprint(self) -> str:
        payload = {
            "action_type": self.action_type,
            "account_ids": sorted(self.account_ids),
            "proposed_changes": self.proposed_changes,
            "source_url": self.source_url or "",
        }
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def to_record(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint(),
            "action_type": self.action_type,
            "account_ids": self.account_ids,
            "current_values": self.current_values,
            "proposed_changes": self.proposed_changes,
            "website_evidence": self.website_evidence,
            "source_url": self.source_url,
            "match_rationale": self.match_rationale,
            "financial_implications": self.financial_implications,
            "match_run_id": self.match_run_id,
        }


def _money(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def requires_chow(account: dict[str, Any]) -> bool:
    return _money(account.get("lifetime_revenue")) > 0 and _money(
        account.get("outstanding_ar")
    ) > 0


def _address_field_changed(
    facility_value: Any,
    crm_value: Any,
    *,
    kind: str,
) -> bool:
    """True only when the website value meaningfully differs from CRM."""
    if kind == "street":
        return normalize_street(facility_value) != normalize_street(crm_value)
    if kind == "zip":
        return normalize_zip(facility_value) != normalize_zip(crm_value)
    if kind in {"city", "state", "name"}:
        return normalize_text(str(facility_value or "")) != normalize_text(
            str(crm_value or "")
        )
    return (facility_value or "") != (crm_value or "")


def _apply_po_box_address_updates(
    updates: dict[str, Any],
    facility: dict[str, Any],
    survivor: dict[str, Any],
) -> None:
    """Replace CRM PO Box billing address with website street — only changed fields."""
    mapping = (
        ("street", "billing_street", "street"),
        ("city", "billing_city", "city"),
        ("state", "billing_state", "state"),
        ("zip", "billing_zip", "zip"),
    )
    for kind, crm_key, facility_key in mapping:
        new_value = facility.get(facility_key)
        if not new_value:
            continue
        if _address_field_changed(new_value, survivor.get(crm_key), kind=kind):
            updates[crm_key] = new_value


def _apply_phone_update(
    updates: dict[str, Any],
    facility: dict[str, Any],
    survivor: dict[str, Any],
) -> None:
    """Propose website phone when it is present and differs from CRM phone."""
    website_phone = (facility.get("phone") or "").strip()
    if not website_phone:
        return
    web_norm = normalize_phone(website_phone)
    if len(web_norm) < 10:
        return
    crm_norm = normalize_phone(survivor.get("phone"))
    if web_norm == crm_norm:
        return
    updates["phone"] = website_phone


def _website_evidence(facility: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": facility.get("name"),
        "street": facility.get("street"),
        "city": facility.get("city"),
        "state": facility.get("state"),
        "zip": facility.get("zip"),
        "phone": facility.get("phone"),
        "care_offerings": facility.get("care_offerings") or [],
        "administrator": facility.get("administrator"),
        "source_url": facility.get("source_url"),
    }


def _account_snapshot(account: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "account_id",
        "name",
        "parent_id",
        "parent_name",
        "billing_street",
        "billing_city",
        "billing_state",
        "billing_zip",
        "phone",
        "care_type",
        "status",
        "lifetime_revenue",
        "outstanding_ar",
        "chow_current_account",
        "duplicate_of_account",
        "note",
    ]
    return {k: account.get(k) for k in keys}


def map_care_type_to_crm(
    *,
    care_type: Optional[str] = None,
    care_offerings: Optional[list[str]] = None,
) -> str:
    """Map a CRM care_type or website offering to a valid CRM care_type.

    Prefer an explicit CRM value when it is already valid. Otherwise map known
    website labels. Return "" rather than writing an unknown label.
    """
    if care_type:
        mapped = _WEBSITE_CARE_TO_CRM.get(care_type.strip().lower())
        if mapped:
            return mapped
        # Already a CRM vocabulary value (or close enough case-wise).
        for known in _WEBSITE_CARE_TO_CRM.values():
            if care_type.strip().lower() == known.lower():
                return known
    for offering in care_offerings or []:
        mapped = _WEBSITE_CARE_TO_CRM.get(str(offering).strip().lower())
        if mapped:
            return mapped
    return ""


def _create_payload_from_facility(
    facility: dict[str, Any],
    *,
    parent_id: str,
    care_type: Optional[str] = None,
) -> dict[str, Any]:
    offerings = facility.get("care_offerings") or []
    resolved_care = map_care_type_to_crm(
        care_type=care_type,
        care_offerings=offerings if isinstance(offerings, list) else [offerings],
    )
    return {
        "name": facility.get("name"),
        "parent_id": parent_id,
        "billing_street": facility.get("street"),
        "billing_city": facility.get("city"),
        "billing_state": facility.get("state"),
        "billing_zip": facility.get("zip"),
        "phone": facility.get("phone") or "",
        "care_type": resolved_care,
        "status": "Active",
        "note": "Proposed from Bellhaven website scrape; pending human approval.",
    }


def _name_needs_update(facility: dict[str, Any], account: dict[str, Any]) -> bool:
    return normalize_name(facility.get("name")) != normalize_name(account.get("name"))


def _strong_duplicate_candidates(
    result: FacilityMatchResult,
    survivor_id: str,
) -> list[dict[str, Any]]:
    losers: list[dict[str, Any]] = []
    for candidate in result.candidates:
        account = candidate.account
        account_id = account.get("account_id")
        if not account_id or account_id == survivor_id:
            continue
        if candidate.identity_score < IDENTITY_SELECT_MIN:
            continue
        # Existing CHOW link: not a duplicate relationship.
        if account.get("chow_current_account") == survivor_id:
            continue
        if result.selected and result.selected.account.get("chow_current_account") == account_id:
            continue
        # Already marked duplicate of survivor.
        if account.get("duplicate_of_account") == survivor_id:
            continue
        losers.append(account)
    return losers


def proposals_for_facility_result(
    result: FacilityMatchResult,
    *,
    bellhaven_parent_id: str,
    expected_parent_name: str,
    match_run_id: int,
) -> list[ProposalDraft]:
    drafts: list[ProposalDraft] = []
    facility = result.facility
    evidence = _website_evidence(facility)
    source_url = facility.get("source_url")

    if result.classification == "ambiguous_match":
        candidate_ids = [
            c.account.get("account_id")
            for c in result.candidates
            if c.account.get("account_id")
        ]
        drafts.append(
            ProposalDraft(
                action_type=ACTION_MANUAL,
                account_ids=[x for x in candidate_ids if x],
                current_values={
                    "candidates": [c.to_dict() for c in result.candidates],
                },
                proposed_changes={
                    "action": "manual_investigation",
                    "reason": "Ambiguous identity; do not create or mutate until reviewed.",
                },
                website_evidence=evidence,
                source_url=source_url,
                match_rationale=(
                    f"classification={result.classification}; "
                    f"identity={result.identity_confidence}; "
                    f"notes={'; '.join(result.notes) or 'none'}"
                ),
                match_run_id=match_run_id,
                questionable=True,
                question_notes=["Ambiguous match left for manual investigation"],
            )
        )
        return drafts

    if result.classification == "unmatched_facility":
        drafts.append(
            ProposalDraft(
                action_type=ACTION_CREATE,
                account_ids=[],
                current_values={},
                proposed_changes={
                    "create_account": _create_payload_from_facility(
                        facility, parent_id=bellhaven_parent_id
                    ),
                },
                website_evidence=evidence,
                source_url=source_url,
                match_rationale=(
                    "No credible CRM identity match across the full account set; "
                    f"propose create under {expected_parent_name}."
                ),
                match_run_id=match_run_id,
            )
        )
        return drafts

    if result.selected is None:
        return drafts

    survivor = result.selected.account
    survivor_id = survivor.get("account_id")
    if not survivor_id:
        return drafts

    rationale_bits = [
        f"classification={result.classification}",
        f"identity={result.identity_confidence}",
        f"score={result.selected.identity_score}",
        f"evidence={', '.join(result.selected.evidence)}",
    ]
    if result.notes:
        rationale_bits.append("notes=" + "; ".join(result.notes))

    parent_wrong = (survivor.get("parent_id") or "") != bellhaven_parent_id
    name_wrong = _name_needs_update(facility, survivor)
    chow = parent_wrong and requires_chow(survivor)

    # --- Parent correction and/or name update on survivor -----------------
    if chow:
        create_payload = _create_payload_from_facility(
            facility,
            parent_id=bellhaven_parent_id,
            care_type=survivor.get("care_type") or None,
        )
        # Prefer website name; keep CRM care_type when present.
        drafts.append(
            ProposalDraft(
                action_type=ACTION_CHOW,
                account_ids=[survivor_id],
                current_values=_account_snapshot(survivor),
                proposed_changes={
                    "steps": [
                        {
                            "op": "create_account",
                            "payload": create_payload,
                        },
                        {
                            "op": "update_account",
                            "account_id": survivor_id,
                            "payload": {
                                "chow_current_account": "{{created_account_id}}",
                            },
                            "preserve_all_other_fields": True,
                        },
                    ],
                    "do_not_modify_old_account_except_chow_link": True,
                },
                website_evidence=evidence,
                source_url=source_url,
                match_rationale="; ".join(rationale_bits)
                + "; CHOW required because lifetime_revenue>0 and outstanding_ar>0.",
                financial_implications={
                    "lifetime_revenue": survivor.get("lifetime_revenue"),
                    "outstanding_ar": survivor.get("outstanding_ar"),
                    "rule": "lifetime_revenue>0 AND outstanding_ar>0 => CHOW",
                    "preserve_on_old_account": True,
                },
                match_run_id=match_run_id,
            )
        )
    else:
        updates: dict[str, Any] = {}
        if parent_wrong:
            updates["parent_id"] = bellhaven_parent_id
        if name_wrong:
            updates["name"] = facility.get("name")
        # Safe verified field fixes when identity is address-strong.
        if "crm_billing_is_po_box" in result.selected.evidence or any(
            d.startswith("crm_billing_address_is_po_box:") for d in result.discrepancies
        ):
            if facility.get("street"):
                _apply_po_box_address_updates(updates, facility, survivor)
        elif normalize_zip(facility.get("zip")) and normalize_zip(
            facility.get("zip")
        ) != normalize_zip(survivor.get("billing_zip")):
            # Only when streets already agree enough that ZIP looks like a typo.
            if normalize_street(facility.get("street")) == normalize_street(
                survivor.get("billing_street")
            ) or any(
                e.startswith("same_house_number") or e.startswith("exact_normalized_street")
                for e in result.selected.evidence
            ):
                updates["billing_zip"] = facility.get("zip")

        # Phone: propose when website has a clear different number (identity already confident).
        if result.identity_confidence == "high":
            _apply_phone_update(updates, facility, survivor)

        if updates:
            if set(updates.keys()) == {"parent_id"}:
                action = ACTION_REPARENT
            else:
                action = ACTION_UPDATE_ACCOUNT

            no_bh_duplicate = result.classification == "potential_duplicates" and parent_wrong and not any(
                (c.account.get("parent_id") == bellhaven_parent_id)
                for c in result.candidates
            )
            drafts.append(
                ProposalDraft(
                    action_type=action,
                    account_ids=[survivor_id],
                    current_values=_account_snapshot(survivor),
                    proposed_changes={
                        "update_account": {
                            "account_id": survivor_id,
                            "fields": updates,
                        }
                    },
                    website_evidence=evidence,
                    source_url=source_url,
                    match_rationale="; ".join(rationale_bits),
                    financial_implications={
                        "lifetime_revenue": survivor.get("lifetime_revenue"),
                        "outstanding_ar": survivor.get("outstanding_ar"),
                        "rule": (
                            "direct_reparent"
                            if parent_wrong
                            else "field_update_only"
                        ),
                    }
                    if parent_wrong or name_wrong
                    else None,
                    match_run_id=match_run_id,
                    questionable=no_bh_duplicate,
                    question_notes=(
                        [
                            "Survivor is not under Bellhaven and no Bellhaven-named "
                            "duplicate exists; reparent/rename choice should be reviewed."
                        ]
                        if no_bh_duplicate
                        else []
                    ),
                )
            )

    # --- Duplicate losers -------------------------------------------------
    if result.classification == "potential_duplicates":
        for loser in _strong_duplicate_candidates(result, survivor_id):
            loser_id = loser.get("account_id")
            if not loser_id:
                continue
            if requires_chow(loser) and (loser.get("parent_id") or "") != bellhaven_parent_id:
                # Financially sensitive loser under another parent: investigate,
                # do not auto-inactivate as duplicate.
                drafts.append(
                    ProposalDraft(
                        action_type=ACTION_MANUAL,
                        account_ids=[loser_id, survivor_id],
                        current_values={
                            "loser": _account_snapshot(loser),
                            "survivor": _account_snapshot(survivor),
                        },
                        proposed_changes={
                            "action": "manual_investigation",
                            "reason": (
                                "Address-level duplicate candidate has revenue and AR; "
                                "confirm whether CHOW/duplicate handling is appropriate."
                            ),
                        },
                        website_evidence=evidence,
                        source_url=source_url,
                        match_rationale="; ".join(rationale_bits),
                        financial_implications={
                            "lifetime_revenue": loser.get("lifetime_revenue"),
                            "outstanding_ar": loser.get("outstanding_ar"),
                        },
                        match_run_id=match_run_id,
                        questionable=True,
                        question_notes=[
                            "Duplicate candidate has lifetime_revenue>0 and outstanding_ar>0"
                        ],
                    )
                )
                continue

            drafts.append(
                ProposalDraft(
                    action_type=ACTION_MARK_DUPLICATE,
                    account_ids=[loser_id, survivor_id],
                    current_values=_account_snapshot(loser),
                    proposed_changes={
                        "update_account": {
                            "account_id": loser_id,
                            "fields": {
                                "status": "Inactive",
                                "duplicate_of_account": survivor_id,
                            },
                        },
                        "survivor_account_id": survivor_id,
                        "survivor_selection_reason": (
                            "Prefer Bellhaven parent, Active status, phone/name evidence, "
                            "then financial history; see matcher survivor ranking."
                        ),
                    },
                    website_evidence=evidence,
                    source_url=source_url,
                    match_rationale="; ".join(rationale_bits)
                    + f"; mark {loser_id} duplicate of survivor {survivor_id}.",
                    financial_implications={
                        "loser_lifetime_revenue": loser.get("lifetime_revenue"),
                        "loser_outstanding_ar": loser.get("outstanding_ar"),
                        "survivor_lifetime_revenue": survivor.get("lifetime_revenue"),
                        "survivor_outstanding_ar": survivor.get("outstanding_ar"),
                    },
                    match_run_id=match_run_id,
                )
            )

    return drafts


def proposals_for_absent_accounts(
    absent: list[dict[str, Any]],
    *,
    match_run_id: int,
) -> list[ProposalDraft]:
    drafts: list[ProposalDraft] = []
    for account in absent:
        account_id = account.get("account_id")
        if not account_id:
            continue
        note = (
            "Facility appears under Bellhaven in CRM but was not found on the current "
            "Bellhaven website scrape. Ownership transfer or closure is not assumed; "
            "set Needs Review pending investigation."
        )
        drafts.append(
            ProposalDraft(
                action_type=ACTION_NEEDS_REVIEW,
                account_ids=[account_id],
                current_values=account,
                proposed_changes={
                    "update_account": {
                        "account_id": account_id,
                        "fields": {
                            "status": "Needs Review",
                            "note": note,
                        },
                    }
                },
                website_evidence={
                    "found_on_website": False,
                    "scrape_run_id": match_run_id,
                },
                source_url=None,
                match_rationale=(
                    "Bellhaven CRM child account had no corresponding website facility "
                    "in the latest successful scrape."
                ),
                match_run_id=match_run_id,
            )
        )
    return drafts


def generate_proposals(report: MatchReport) -> list[ProposalDraft]:
    parent_id = report.bellhaven_parent.get("account_id")
    if not parent_id:
        raise RuntimeError("Bellhaven parent account id missing from match report")

    drafts: list[ProposalDraft] = []
    for result in report.facility_results:
        drafts.extend(
            proposals_for_facility_result(
                result,
                bellhaven_parent_id=parent_id,
                expected_parent_name=report.expected_parent_name,
                match_run_id=report.run_id,
            )
        )
    drafts.extend(
        proposals_for_absent_accounts(
            report.bellhaven_absent_from_website,
            match_run_id=report.run_id,
        )
    )
    return drafts


@dataclass
class PersistenceStats:
    inserted: int = 0
    skipped_existing_pending: int = 0
    skipped_already_decided: int = 0
    skipped_conflict: int = 0
    inserted_ids: list[int] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)


def persist_proposals(
    drafts: list[ProposalDraft],
    *,
    db_path: Path = DEFAULT_DB_PATH,
) -> PersistenceStats:
    db = Database(db_path)
    stats = PersistenceStats()
    try:
        for draft in drafts:
            outcome, proposal_id = db.insert_proposal(draft.to_record())
            if outcome == "inserted":
                stats.inserted += 1
                if proposal_id is not None:
                    stats.inserted_ids.append(proposal_id)
            elif outcome == "skipped_existing_pending":
                stats.skipped_existing_pending += 1
            elif outcome == "skipped_already_decided":
                stats.skipped_already_decided += 1
            elif outcome == "skipped_conflict":
                stats.skipped_conflict += 1
                stats.conflicts.append(
                    f"{draft.action_type} fingerprint={draft.fingerprint()[:12]} "
                    f"accounts={draft.account_ids} blocked_by_proposal_id={proposal_id}"
                )
            logger.info(
                "Proposal %s action=%s accounts=%s fingerprint=%s",
                outcome,
                draft.action_type,
                draft.account_ids,
                draft.fingerprint()[:12],
            )
    finally:
        db.close()
    return stats


def print_proposal_report(
    drafts: list[ProposalDraft],
    stats: PersistenceStats,
) -> None:
    by_action: dict[str, list[ProposalDraft]] = {}
    for draft in drafts:
        by_action.setdefault(draft.action_type, []).append(draft)

    print("\n=== Reconciliation proposal report ===")
    print(f"Drafts generated:     {len(drafts)}")
    print(f"Inserted:             {stats.inserted}")
    print(f"Skipped (pending):    {stats.skipped_existing_pending}")
    print(f"Skipped (decided):    {stats.skipped_already_decided}")
    print(f"Skipped (conflict):   {stats.skipped_conflict}")

    for action, items in sorted(by_action.items()):
        print(f"\n--- {action} ({len(items)}) ---")
        for draft in items:
            fac_name = (draft.website_evidence or {}).get("name") or "(no website facility)"
            print(f"* {fac_name}")
            print(f"  accounts: {draft.account_ids or '—'}")
            print(f"  changes:  {json.dumps(draft.proposed_changes, ensure_ascii=False)}")
            if draft.financial_implications:
                print(
                    f"  financial:{json.dumps(draft.financial_implications, ensure_ascii=False)}"
                )
            print(f"  rationale:{draft.match_rationale}")
            if draft.questionable:
                print(f"  QUESTIONABLE: {'; '.join(draft.question_notes) or 'review needed'}")

    questionable = [d for d in drafts if d.questionable]
    if questionable:
        print(f"\n--- Questionable proposals ({len(questionable)}) ---")
        for draft in questionable:
            print(
                f"* {draft.action_type} accounts={draft.account_ids}: "
                f"{'; '.join(draft.question_notes)}"
            )

    if stats.conflicts:
        print(f"\n--- Conflicts skipped ({len(stats.conflicts)}) ---")
        for item in stats.conflicts:
            print(f"* {item}")


def run_reconciliation(*, db_path: Path = DEFAULT_DB_PATH) -> int:
    report = run_matching(db_path=db_path)
    drafts = generate_proposals(report)
    stats = persist_proposals(drafts, db_path=db_path)
    print_proposal_report(drafts, stats)

    out_dir = ROOT / "data" / "matching"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"proposals_run_{report.run_id}.json"
    out_path.write_text(
        json.dumps(
            {
                "match_run_id": report.run_id,
                "bellhaven_parent": report.bellhaven_parent,
                "draft_count": len(drafts),
                "persistence": {
                    "inserted": stats.inserted,
                    "skipped_existing_pending": stats.skipped_existing_pending,
                    "skipped_already_decided": stats.skipped_already_decided,
                    "skipped_conflict": stats.skipped_conflict,
                    "conflicts": stats.conflicts,
                },
                "proposals": [
                    {
                        **draft.to_record(),
                        "questionable": draft.questionable,
                        "question_notes": draft.question_notes,
                        "review_status": "pending",
                        "execution_status": "not_executed",
                    }
                    for draft in drafts
                ],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"\nWrote proposal snapshot to {out_path}")
    return 0


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    load_dotenv(ROOT / ".env")
    return run_reconciliation()


if __name__ == "__main__":
    raise SystemExit(main())
