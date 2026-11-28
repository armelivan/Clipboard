"""Plain-language labels for review UI / API responses."""

from __future__ import annotations

from typing import Any

ACTION_COPY: dict[str, dict[str, str]] = {
    "create_account": {
        "label": "Add missing facility",
        "verb": "Create a new CRM record",
        "blurb": "This facility is on the Bellhaven website, but not in the CRM.",
    },
    "update_account": {
        "label": "Update facility details",
        "verb": "Update existing CRM fields",
        "blurb": "We found the facility, but some details look outdated.",
    },
    "reparent_account": {
        "label": "Fix parent company",
        "verb": "Move under Bellhaven",
        "blurb": "This facility should report to Bellhaven, but CRM has a different parent.",
    },
    "chow_create_and_link": {
        "label": "Change of ownership (CHOW)",
        "verb": "Create a new Bellhaven record and keep the old one for billing history",
        "blurb": (
            "Because this account has revenue and unpaid balances, we keep the old CRM "
            "record for history and create a new one under Bellhaven."
        ),
    },
    "mark_duplicate": {
        "label": "Mark as duplicate",
        "verb": "Deactivate a duplicate CRM record",
        "blurb": "More than one CRM record appears to be the same physical facility.",
    },
    "needs_review": {
        "label": "Needs investigation",
        "verb": "Flag for follow-up",
        "blurb": (
            "This facility is in the CRM under Bellhaven, but it no longer appears on "
            "the website. We should not assume it closed."
        ),
    },
    "manual_investigation": {
        "label": "Needs manual review",
        "verb": "Investigate before changing anything",
        "blurb": "The match is unclear. Do not approve automatic changes yet.",
    },
}


def action_meta(action_type: str) -> dict[str, str]:
    return ACTION_COPY.get(
        action_type,
        {
            "label": action_type.replace("_", " ").title(),
            "verb": action_type,
            "blurb": "Review this suggested change carefully.",
        },
    )


def workflow_column(review_status: str, execution_status: str) -> str:
    if execution_status in {"failed", "partial"}:
        return "needs_attention"
    if review_status == "rejected":
        return "rejected"
    if review_status == "approved" and execution_status == "succeeded":
        return "applied"
    if review_status == "approved":
        return "approved"
    return "needs_decision"


def facility_name(website_evidence: dict[str, Any], current_values: dict[str, Any], proposal_id: int) -> str:
    if website_evidence.get("name"):
        return str(website_evidence["name"])
    if isinstance(current_values, dict) and current_values.get("name"):
        return str(current_values["name"])
    return f"Item #{proposal_id}"


def human_change_lines(
    action_type: str,
    changes: dict[str, Any],
    current: dict[str, Any],
) -> list[str]:
    lines: list[str] = []

    if action_type == "create_account":
        payload = changes.get("create_account") or {}
        lines.append(f"Create {payload.get('name', 'a new facility')} under Bellhaven.")
        address = ", ".join(
            str(payload.get(k) or "")
            for k in ("billing_street", "billing_city", "billing_state", "billing_zip")
            if payload.get(k)
        )
        if address:
            lines.append(f"Address: {address}")
        if payload.get("phone"):
            lines.append(f"Phone: {payload['phone']}")
        return lines

    if action_type == "chow_create_and_link":
        steps = changes.get("steps") or []
        create = next((s for s in steps if s.get("op") == "create_account"), {})
        payload = create.get("payload") or {}
        lines.append(
            "Keep the existing CRM record for history "
            f"({current.get('name') or current.get('account_id') or 'current account'})."
        )
        lines.append(
            f"Create a new active record under Bellhaven named "
            f"{payload.get('name', 'the website facility')}."
        )
        lines.append("Link the old record to the new one for ownership tracking.")
        lines.append("Do not erase revenue or unpaid balances on the old record.")
        return lines

    update = changes.get("update_account") or {}
    fields = update.get("fields") or {}

    if action_type == "mark_duplicate":
        survivor = changes.get("survivor_account_id") or "the main record"
        lines.append("Mark this CRM record as Inactive.")
        lines.append(f"Point it to the surviving record ({survivor}).")
        return lines

    if action_type == "needs_review":
        lines.append("Set status to Needs Review.")
        if fields.get("note"):
            lines.append(f"Add note: {fields['note']}")
        return lines

    for key, new_value in fields.items():
        old_value = current.get(key)
        if _values_equivalent(key, old_value, new_value):
            continue
        if key == "parent_id":
            lines.append(
                "Change parent company from "
                f"{current.get('parent_name') or old_value or 'none'} "
                "to Bellhaven Senior Living."
            )
        elif key == "status":
            lines.append(f"Change status from {old_value or '—'} to {new_value}.")
        else:
            label = key.replace("_", " ")
            lines.append(f"Change {label} from {old_value or '—'} to {new_value}.")
    return lines or ["No field-level changes listed."]


def _values_equivalent(key: str, old_value: Any, new_value: Any) -> bool:
    """Skip no-op lines like city Ashtabula → Ashtabula."""
    if old_value is None and new_value is None:
        return True
    if key in {"billing_zip", "zip"}:
        old_digits = "".join(ch for ch in str(old_value or "") if ch.isdigit())[:5]
        new_digits = "".join(ch for ch in str(new_value or "") if ch.isdigit())[:5]
        return old_digits == new_digits and bool(old_digits)
    if key == "parent_id":
        return str(old_value or "") == str(new_value or "")
    return str(old_value or "").strip().casefold() == str(new_value or "").strip().casefold()
