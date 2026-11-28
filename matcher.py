"""Entity matching: website facilities ↔ CRM accounts (read-only, no CRM writes)."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv

from crm_client import CrmClient
from db.store import DEFAULT_DB_PATH, Database

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent

# Identity score weights (deterministic, explainable).
WEIGHT_EXACT_STREET_ZIP = 50
WEIGHT_STREET_SIM_ZIP = 35
WEIGHT_HOUSE_ZIP = 40
WEIGHT_HOUSE_CITY = 30
WEIGHT_PHONE = 20
WEIGHT_NAME_EXACT = 18
WEIGHT_NAME_HIGH = 12
WEIGHT_NAME_MED = 6
WEIGHT_STATE_CONFLICT = -40
WEIGHT_CITY_CONFLICT = -15

IDENTITY_SELECT_MIN = 45
IDENTITY_PLAUSIBLE_MIN = 30
AMBIGUITY_MARGIN = 10

DIRECTIONAL = {
    "north": "n",
    "south": "s",
    "east": "e",
    "west": "w",
    "northeast": "ne",
    "northwest": "nw",
    "southeast": "se",
    "southwest": "sw",
}

STREET_SUFFIXES = {
    "street": "st",
    "road": "rd",
    "drive": "dr",
    "avenue": "ave",
    "boulevard": "blvd",
    "lane": "ln",
    "court": "ct",
    "place": "pl",
    "terrace": "ter",
    "circle": "cir",
    "highway": "hwy",
    "parkway": "pkwy",
    "pike": "pike",
    "pk": "pike",
}


# ---------------------------------------------------------------------------
# Normalization (original values are always preserved on input records)
# ---------------------------------------------------------------------------


def normalize_text(value: Optional[str]) -> str:
    text = (value or "").casefold()
    text = text.replace("&", " and ")
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_zip(value: Optional[str]) -> str:
    digits = re.sub(r"\D", "", value or "")
    return digits[:5] if digits else ""


def normalize_phone(value: Optional[str]) -> str:
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits[-10:] if len(digits) >= 10 else digits


def normalize_state(value: Optional[str]) -> str:
    return (value or "").strip().upper()


def is_po_box(value: Optional[str]) -> bool:
    return bool(re.search(r"\bp\.?\s*o\.?\s*box\b", value or "", flags=re.I))


def normalize_street(value: Optional[str]) -> str:
    if not value:
        return ""
    if is_po_box(value):
        return f"POBOX:{normalize_text(value)}"

    text = normalize_text(value)
    tokens: list[str] = []
    for token in text.split():
        if token in DIRECTIONAL:
            tokens.append(DIRECTIONAL[token])
        elif token in STREET_SUFFIXES:
            tokens.append(STREET_SUFFIXES[token])
        else:
            tokens.append(token)
    return " ".join(tokens)


def street_house_number(normalized_street: str) -> str:
    if not normalized_street or normalized_street.startswith("POBOX:"):
        return ""
    match = re.match(r"^(\d+[a-z]?)\b", normalized_street)
    return match.group(1) if match else ""


def normalize_name(value: Optional[str]) -> str:
    text = normalize_text(value)
    # Light canonicalization for common healthcare phrasing.
    replacements = {
        "centre": "center",
        "rehabilitation": "rehab",
        "nursing and rehab": "rehab and nursing",
        "rehab and nursing": "rehab and nursing",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    text = re.sub(r"\bthe\b", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def name_similarity(a: Optional[str], b: Optional[str]) -> float:
    left = normalize_name(a)
    right = normalize_name(b)
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def is_corporate_parent_account(account: dict[str, Any]) -> bool:
    name = account.get("name") or ""
    return "(parent account)" in name.casefold()


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class ScoredCandidate:
    account: dict[str, Any]
    identity_score: int
    evidence: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        account = self.account
        return {
            "account_id": account.get("account_id"),
            "name": account.get("name"),
            "billing_street": account.get("billing_street"),
            "billing_city": account.get("billing_city"),
            "billing_state": account.get("billing_state"),
            "billing_zip": account.get("billing_zip"),
            "phone": account.get("phone"),
            "parent_id": account.get("parent_id"),
            "parent_name": account.get("parent_name"),
            "status": account.get("status"),
            "care_type": account.get("care_type"),
            "duplicate_of_account": account.get("duplicate_of_account") or "",
            "chow_current_account": account.get("chow_current_account") or "",
            "lifetime_revenue": account.get("lifetime_revenue"),
            "outstanding_ar": account.get("outstanding_ar"),
            "identity_score": self.identity_score,
            "evidence": self.evidence,
            "conflicts": self.conflicts,
        }


@dataclass
class FacilityMatchResult:
    facility: dict[str, Any]
    candidates: list[ScoredCandidate]
    selected: Optional[ScoredCandidate]
    identity_confidence: str
    classification: str
    discrepancies: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "facility": self.facility,
            "candidates": [c.to_dict() for c in self.candidates],
            "selected_account_id": (
                self.selected.account.get("account_id") if self.selected else None
            ),
            "selected": self.selected.to_dict() if self.selected else None,
            "identity_confidence": self.identity_confidence,
            "classification": self.classification,
            "discrepancies": self.discrepancies,
            "notes": self.notes,
        }


@dataclass
class MatchReport:
    run_id: int
    expected_parent_name: str
    bellhaven_parent: dict[str, Any]
    facility_results: list[FacilityMatchResult]
    bellhaven_absent_from_website: list[dict[str, Any]]
    summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "expected_parent_name": self.expected_parent_name,
            "bellhaven_parent": {
                "account_id": self.bellhaven_parent.get("account_id"),
                "name": self.bellhaven_parent.get("name"),
            },
            "summary": self.summary,
            "facility_results": [r.to_dict() for r in self.facility_results],
            "bellhaven_absent_from_website": self.bellhaven_absent_from_website,
        }


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


def score_account_against_facility(
    facility: dict[str, Any],
    account: dict[str, Any],
) -> ScoredCandidate:
    evidence: list[str] = []
    conflicts: list[str] = []
    score = 0

    f_street = normalize_street(facility.get("street"))
    a_street = normalize_street(account.get("billing_street"))
    f_zip = normalize_zip(facility.get("zip"))
    a_zip = normalize_zip(account.get("billing_zip"))
    f_city = normalize_text(facility.get("city"))
    a_city = normalize_text(account.get("billing_city"))
    f_state = normalize_state(facility.get("state"))
    a_state = normalize_state(account.get("billing_state"))
    f_phone = normalize_phone(facility.get("phone"))
    a_phone = normalize_phone(account.get("phone"))
    crm_po = is_po_box(account.get("billing_street"))

    # Geography first: hard conflicts heavily demote identity.
    if f_state and a_state and f_state != a_state:
        score += WEIGHT_STATE_CONFLICT
        conflicts.append(f"state_conflict:{f_state}!={a_state}")
    elif f_city and a_city and f_city != a_city and f_zip and a_zip and f_zip != a_zip:
        score += WEIGHT_CITY_CONFLICT
        conflicts.append(f"city_conflict:{facility.get('city')}!={account.get('billing_city')}")

    if crm_po:
        evidence.append("crm_billing_is_po_box")
        # PO Box billing cannot confirm street identity; lean on phone/name/geo.
        if f_state and a_state and f_state == a_state:
            if f_city and a_city and f_city == a_city:
                score += 15
                evidence.append("po_box_same_city_state")
            else:
                score += 8
                evidence.append("po_box_same_state")
    else:
        if f_street and a_street and f_street == a_street and f_zip and f_zip == a_zip:
            score += WEIGHT_EXACT_STREET_ZIP
            evidence.append("exact_normalized_street_and_zip")
        else:
            f_house = street_house_number(f_street)
            a_house = street_house_number(a_street)
            street_sim = (
                SequenceMatcher(None, f_street, a_street).ratio()
                if f_street and a_street
                else 0.0
            )
            if (
                f_house
                and a_house
                and f_house == a_house
                and f_zip
                and a_zip
                and f_zip == a_zip
            ):
                score += WEIGHT_HOUSE_ZIP
                evidence.append("same_house_number_and_zip")
                if street_sim >= 0.85:
                    score += max(0, WEIGHT_STREET_SIM_ZIP - WEIGHT_HOUSE_ZIP)
                    evidence.append(f"street_similarity:{street_sim:.2f}")
            elif f_house and a_house and f_house == a_house and f_city and f_city == a_city:
                score += WEIGHT_HOUSE_CITY
                evidence.append("same_house_number_and_city")
            elif street_sim >= 0.9 and f_zip and f_zip == a_zip:
                score += WEIGHT_STREET_SIM_ZIP
                evidence.append(f"street_similarity:{street_sim:.2f}_and_zip")

    if f_phone and a_phone and f_phone == a_phone:
        score += WEIGHT_PHONE
        evidence.append("phone_exact")

    sim = name_similarity(facility.get("name"), account.get("name"))
    if sim >= 0.98:
        score += WEIGHT_NAME_EXACT
        evidence.append(f"name_similarity:{sim:.2f}")
    elif sim >= 0.88:
        score += WEIGHT_NAME_HIGH
        evidence.append(f"name_similarity:{sim:.2f}")
    elif sim >= 0.75:
        score += WEIGHT_NAME_MED
        evidence.append(f"name_similarity:{sim:.2f}")

    if account.get("duplicate_of_account"):
        evidence.append(
            f"already_marked_duplicate_of:{account.get('duplicate_of_account')}"
        )
    if account.get("chow_current_account"):
        evidence.append(f"chow_current_account:{account.get('chow_current_account')}")

    # Name-only attraction across conflicting geography is not enough.
    strong_address = any(
        token in " ".join(evidence)
        for token in (
            "exact_normalized_street_and_zip",
            "same_house_number_and_zip",
            "street_similarity",
            "same_house_number_and_city",
        )
    )
    if conflicts and not strong_address and "phone_exact" not in evidence:
        if score > 0:
            evidence.append("demoted_non_geographic_name_match")
        score = min(score, 0)

    return ScoredCandidate(
        account=account,
        identity_score=score,
        evidence=evidence,
        conflicts=conflicts,
    )


def _survivor_rank_key(
    candidate: ScoredCandidate,
    *,
    bellhaven_parent_id: str,
) -> tuple:
    account = candidate.account
    under_bellhaven = 1 if account.get("parent_id") == bellhaven_parent_id else 0
    active = 1 if (account.get("status") or "").casefold() == "active" else 0
    not_duplicate = 0 if account.get("duplicate_of_account") else 1
    not_chow_old = 0 if account.get("chow_current_account") else 1
    phone_ev = 1 if "phone_exact" in candidate.evidence else 0
    name_ev = next(
        (
            float(item.split(":")[1])
            for item in candidate.evidence
            if item.startswith("name_similarity:")
        ),
        0.0,
    )
    revenue = account.get("lifetime_revenue") or 0
    try:
        revenue_val = float(revenue)
    except (TypeError, ValueError):
        revenue_val = 0.0
    return (
        candidate.identity_score,
        under_bellhaven,
        active,
        not_duplicate,
        not_chow_old,
        phone_ev,
        name_ev,
        revenue_val,
    )


def _filter_chow_duplicates(candidates: list[ScoredCandidate]) -> list[ScoredCandidate]:
    """Annotate CHOW pairs so they are not mistaken for ordinary duplicates."""
    by_id = {c.account.get("account_id"): c for c in candidates}
    for candidate in candidates:
        current_id = candidate.account.get("chow_current_account") or ""
        if current_id and current_id in by_id:
            candidate.evidence.append(
                f"chow_pair_with:{current_id} (historical/current; not a plain duplicate)"
            )
            by_id[current_id].evidence.append(
                f"chow_successor_of:{candidate.account.get('account_id')}"
            )
    return candidates


def detect_discrepancies(
    facility: dict[str, Any],
    selected: ScoredCandidate,
    *,
    bellhaven_parent_id: str,
    expected_parent_name: str,
) -> list[str]:
    account = selected.account
    discrepancies: list[str] = []

    if normalize_name(facility.get("name")) != normalize_name(account.get("name")):
        discrepancies.append(
            f"outdated_or_different_name: website={facility.get('name')!r} "
            f"crm={account.get('name')!r}"
        )

    parent_id = account.get("parent_id") or ""
    if parent_id != bellhaven_parent_id:
        discrepancies.append(
            "incorrect_parent: "
            f"expected_id={bellhaven_parent_id} ({expected_parent_name}), "
            f"crm_parent_id={parent_id or None!r} "
            f"crm_parent_name={account.get('parent_name') or None!r}"
        )

    f_phone = normalize_phone(facility.get("phone"))
    a_phone = normalize_phone(account.get("phone"))
    if f_phone and a_phone and f_phone != a_phone:
        discrepancies.append(
            f"phone_mismatch: website={facility.get('phone')!r} crm={account.get('phone')!r}"
        )

    if is_po_box(account.get("billing_street")):
        discrepancies.append(
            f"crm_billing_address_is_po_box: {account.get('billing_street')!r} "
            f"(website street={facility.get('street')!r})"
        )
    else:
        if normalize_street(facility.get("street")) != normalize_street(
            account.get("billing_street")
        ):
            discrepancies.append(
                f"street_differs: website={facility.get('street')!r} "
                f"crm={account.get('billing_street')!r}"
            )
        if normalize_zip(facility.get("zip")) != normalize_zip(account.get("billing_zip")):
            discrepancies.append(
                f"zip_differs: website={facility.get('zip')!r} "
                f"crm={account.get('billing_zip')!r}"
            )

    if (account.get("status") or "").casefold() != "active":
        discrepancies.append(f"crm_status_not_active: {account.get('status')!r}")

    if account.get("duplicate_of_account"):
        discrepancies.append(
            f"account_already_marked_duplicate_of:{account.get('duplicate_of_account')}"
        )

    return discrepancies


def classify_match(
    plausible: list[ScoredCandidate],
    selected: Optional[ScoredCandidate],
    *,
    bellhaven_parent_id: str,
) -> tuple[str, str, list[str]]:
    """Return (classification, identity_confidence, notes)."""
    notes: list[str] = []
    if not plausible or selected is None:
        return "unmatched_facility", "none", notes

    high = [c for c in plausible if c.identity_score >= IDENTITY_SELECT_MIN]
    # Duplicate cluster: multiple strong address-level identities.
    strong_address = []
    for candidate in high:
        joined = " ".join(candidate.evidence)
        has_address = any(
            marker in joined
            for marker in (
                "exact_normalized_street_and_zip",
                "same_house_number_and_zip",
                "street_similarity",
            )
        )
        has_phone_and_name = (
            "phone_exact" in candidate.evidence
            and "name_similarity" in joined
        )
        if has_address or has_phone_and_name:
            strong_address.append(candidate)

    # CHOW pairs: if exactly two strong candidates linked by CHOW, not duplicates.
    chow_linked_pair = False
    if len(strong_address) == 2:
        a, b = strong_address
        a_id, b_id = a.account.get("account_id"), b.account.get("account_id")
        if (a.account.get("chow_current_account") == b_id) or (
            b.account.get("chow_current_account") == a_id
        ):
            chow_linked_pair = True
            notes.append("CHOW-linked accounts treated as historical/current, not duplicates")

    if len(strong_address) >= 2 and not chow_linked_pair:
        # If one is already marked duplicate_of the other, still report cluster.
        notes.append(
            "Multiple CRM accounts share strong physical identity evidence for one website facility"
        )
        return "potential_duplicates", "high", notes

    if len(high) >= 2:
        top, second = high[0], high[1]
        if top.identity_score - second.identity_score < AMBIGUITY_MARGIN:
            return "ambiguous_match", "medium", notes

    if selected.identity_score >= IDENTITY_SELECT_MIN:
        return "confident_match", "high", notes
    if selected.identity_score >= IDENTITY_PLAUSIBLE_MIN:
        return "ambiguous_match", "medium", notes
    return "unmatched_facility", "low", notes


def match_facility(
    facility: dict[str, Any],
    facility_accounts: list[dict[str, Any]],
    *,
    bellhaven_parent_id: str,
    expected_parent_name: str,
) -> FacilityMatchResult:
    scored = [
        score_account_against_facility(facility, account)
        for account in facility_accounts
    ]
    scored = _filter_chow_duplicates(scored)
    scored.sort(
        key=lambda c: _survivor_rank_key(c, bellhaven_parent_id=bellhaven_parent_id),
        reverse=True,
    )

    plausible = [c for c in scored if c.identity_score >= IDENTITY_PLAUSIBLE_MIN]
    # Keep a short candidate shortlist for explainability.
    shortlist = plausible[:8] if plausible else scored[:3]
    selected = plausible[0] if plausible else None

    classification, confidence, notes = classify_match(
        plausible,
        selected,
        bellhaven_parent_id=bellhaven_parent_id,
    )

    discrepancies: list[str] = []
    if classification == "unmatched_facility":
        selected = None
        confidence = "none"
    elif selected is not None:
        discrepancies = detect_discrepancies(
            facility,
            selected,
            bellhaven_parent_id=bellhaven_parent_id,
            expected_parent_name=expected_parent_name,
        )
        if classification == "potential_duplicates":
            other_ids = [
                c.account.get("account_id")
                for c in shortlist
                if c.account.get("account_id") != selected.account.get("account_id")
                and c.identity_score >= IDENTITY_SELECT_MIN
            ]
            discrepancies.append(
                "duplicate_candidates: " + ", ".join(x for x in other_ids if x)
            )

    return FacilityMatchResult(
        facility=facility,
        candidates=shortlist,
        selected=selected,
        identity_confidence=confidence,
        classification=classification,
        discrepancies=discrepancies,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def _facility_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    care = row["care_offerings"]
    try:
        care_offerings = json.loads(care) if care else []
    except json.JSONDecodeError:
        care_offerings = [care] if care else []
    return {
        "name": row["name"],
        "street": row["street"],
        "city": row["city"],
        "state": row["state"],
        "zip": row["zip"],
        "care_offerings": care_offerings,
        "phone": row["phone"],
        "administrator": row["administrator"],
        "source_url": row["source_url"],
        "scraped_at": row["scraped_at"],
        "run_id": row["run_id"],
    }


def load_latest_facilities(db: Database) -> tuple[int, str, list[dict[str, Any]]]:
    run_id = db.latest_successful_run_id()
    if run_id is None:
        raise RuntimeError("No successful scrape run found in SQLite")

    run = next((r for r in db.list_runs() if r["id"] == run_id), None)
    parent_name = (run["parent_name"] if run else None) or os.getenv(
        "EXPECTED_PARENT_NAME", "Bellhaven Senior Living"
    )
    facilities = [_facility_row_to_dict(row) for row in db.facility_snapshots_for_run(run_id)]
    return run_id, parent_name, facilities


def run_matching(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    client: Optional[CrmClient] = None,
) -> MatchReport:
    db = Database(db_path)
    try:
        run_id, expected_parent_name, facilities = load_latest_facilities(db)
    finally:
        db.close()

    crm = client or CrmClient()
    accounts = crm.get_all_accounts()
    bellhaven_parent = crm.find_parent_account(expected_parent_name)
    bellhaven_parent_id = bellhaven_parent["account_id"]

    facility_accounts = [a for a in accounts if not is_corporate_parent_account(a)]
    logger.info(
        "Matching %s facilities against %s non-parent CRM accounts (parent=%s)",
        len(facilities),
        len(facility_accounts),
        bellhaven_parent.get("name"),
    )

    results = [
        match_facility(
            facility,
            facility_accounts,
            bellhaven_parent_id=bellhaven_parent_id,
            expected_parent_name=expected_parent_name,
        )
        for facility in facilities
    ]

    matched_account_ids = {
        r.selected.account.get("account_id")
        for r in results
        if r.selected is not None
    }
    # Also count strong non-selected duplicate candidates as "represented".
    for result in results:
        for candidate in result.candidates:
            if candidate.identity_score >= IDENTITY_SELECT_MIN:
                matched_account_ids.add(candidate.account.get("account_id"))

    bellhaven_children = [
        a
        for a in accounts
        if a.get("parent_id") == bellhaven_parent_id and not is_corporate_parent_account(a)
    ]
    absent = []
    for account in bellhaven_children:
        account_id = account.get("account_id")
        if account_id in matched_account_ids:
            continue
        # Skip already-marked duplicates of a matched survivor.
        dup_of = account.get("duplicate_of_account") or ""
        if dup_of and dup_of in matched_account_ids:
            continue
        # Skip CHOW historical rows superseded by a matched current account.
        chow_to = account.get("chow_current_account") or ""
        if chow_to and chow_to in matched_account_ids:
            continue
        absent.append(
            {
                "account_id": account_id,
                "name": account.get("name"),
                "billing_street": account.get("billing_street"),
                "billing_city": account.get("billing_city"),
                "billing_state": account.get("billing_state"),
                "billing_zip": account.get("billing_zip"),
                "status": account.get("status"),
                "phone": account.get("phone"),
                "duplicate_of_account": dup_of,
                "chow_current_account": chow_to,
            }
        )

    summary = _build_summary(results, absent)
    return MatchReport(
        run_id=run_id,
        expected_parent_name=expected_parent_name,
        bellhaven_parent=bellhaven_parent,
        facility_results=results,
        bellhaven_absent_from_website=absent,
        summary=summary,
    )


def _build_summary(
    results: list[FacilityMatchResult],
    absent: list[dict[str, Any]],
) -> dict[str, Any]:
    def count(classification: str) -> int:
        return sum(1 for r in results if r.classification == classification)

    incorrect_parent = 0
    outdated_names = 0
    for result in results:
        if result.selected is None:
            continue
        if any(d.startswith("incorrect_parent:") for d in result.discrepancies):
            incorrect_parent += 1
        if any(d.startswith("outdated_or_different_name:") for d in result.discrepancies):
            outdated_names += 1

    return {
        "facilities_processed": len(results),
        "confident_matches": count("confident_match"),
        "ambiguous_matches": count("ambiguous_match"),
        "potential_duplicates": count("potential_duplicates"),
        "unmatched_facilities": count("unmatched_facility"),
        "incorrect_parent_relationships": incorrect_parent,
        "outdated_or_different_names": outdated_names,
        "bellhaven_crm_absent_from_website": len(absent),
    }


def print_report(report: MatchReport) -> None:
    summary = report.summary
    print("\n=== Matching report ===")
    print(f"Scrape run_id:              {report.run_id}")
    print(
        f"Bellhaven parent:           {report.bellhaven_parent.get('name')} "
        f"({report.bellhaven_parent.get('account_id')})"
    )
    print(f"Facilities processed:       {summary['facilities_processed']}")
    print(f"Confident matches:          {summary['confident_matches']}")
    print(f"Ambiguous matches:          {summary['ambiguous_matches']}")
    print(f"Potential duplicates:       {summary['potential_duplicates']}")
    print(f"Unmatched facilities:       {summary['unmatched_facilities']}")
    print(f"Incorrect parents:          {summary['incorrect_parent_relationships']}")
    print(f"Outdated/different names:   {summary['outdated_or_different_names']}")
    print(f"BH CRM absent from website: {summary['bellhaven_crm_absent_from_website']}")

    def section(title: str, predicate) -> None:
        rows = [r for r in report.facility_results if predicate(r)]
        if not rows:
            return
        print(f"\n--- {title} ({len(rows)}) ---")
        for result in rows:
            fac = result.facility
            print(f"* {fac.get('name')} | {fac.get('street')}, {fac.get('city')} {fac.get('state')}")
            print(
                f"  classification={result.classification} "
                f"identity={result.identity_confidence}"
            )
            if result.selected:
                sel = result.selected.account
                print(
                    f"  selected: {sel.get('name')} ({sel.get('account_id')}) "
                    f"parent={sel.get('parent_name')!r} score={result.selected.identity_score}"
                )
                print(f"  evidence: {', '.join(result.selected.evidence) or '—'}")
            if result.discrepancies:
                for item in result.discrepancies:
                    print(f"  discrepancy: {item}")
            if result.notes:
                for note in result.notes:
                    print(f"  note: {note}")
            if result.classification in {"ambiguous_match", "potential_duplicates"}:
                for candidate in result.candidates[:5]:
                    print(
                        f"  candidate[{candidate.identity_score}]: "
                        f"{candidate.account.get('name')} "
                        f"({candidate.account.get('account_id')}) "
                        f"parent={candidate.account.get('parent_name')!r} "
                        f"evidence={candidate.evidence}"
                    )

    section("Unmatched website facilities", lambda r: r.classification == "unmatched_facility")
    section("Ambiguous matches", lambda r: r.classification == "ambiguous_match")
    section("Potential duplicates", lambda r: r.classification == "potential_duplicates")
    section(
        "Confident matches with incorrect parent",
        lambda r: r.classification in {"confident_match", "potential_duplicates"}
        and any(d.startswith("incorrect_parent:") for d in r.discrepancies),
    )
    section(
        "Confident matches with name differences",
        lambda r: r.selected is not None
        and any(d.startswith("outdated_or_different_name:") for d in r.discrepancies),
    )

    if report.bellhaven_absent_from_website:
        print(
            f"\n--- Bellhaven CRM accounts absent from website "
            f"({len(report.bellhaven_absent_from_website)}) ---"
        )
        for account in report.bellhaven_absent_from_website:
            print(
                f"* {account.get('name')} ({account.get('account_id')}) | "
                f"{account.get('billing_street')}, {account.get('billing_city')} "
                f"{account.get('billing_state')} {account.get('billing_zip')} | "
                f"status={account.get('status')}"
            )


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    load_dotenv(ROOT / ".env")
    report = run_matching()
    print_report(report)

    out_dir = ROOT / "data" / "matching"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"match_run_{report.run_id}.json"
    out_path.write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"\nWrote detailed results to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
