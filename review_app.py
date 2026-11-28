"""Legacy Streamlit review UI.

Prefer the TypeScript board:
  ./scripts/run_review_ui.sh
  # http://127.0.0.1:5173

Launch this legacy UI with:
  streamlit run review_app.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import streamlit as st
from dotenv import load_dotenv

from db.store import DEFAULT_DB_PATH, Database
from executor import ProposalExecutor

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

st.set_page_config(
    page_title="Facility review",
    page_icon="🏠",
    layout="wide",
    initial_sidebar_state="expanded",
)

ACTION_COPY = {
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

FIELD_LABELS = {
    "name": "Facility name",
    "parent_id": "Parent company ID",
    "parent_name": "Parent company",
    "billing_street": "Street address",
    "billing_city": "City",
    "billing_state": "State",
    "billing_zip": "ZIP code",
    "phone": "Phone",
    "status": "Status",
    "care_type": "Care type",
    "note": "Note",
    "duplicate_of_account": "Duplicate of",
    "chow_current_account": "Current ownership record",
    "lifetime_revenue": "Lifetime revenue",
    "outstanding_ar": "Outstanding balance (AR)",
    "street": "Street address",
    "city": "City",
    "state": "State",
    "zip": "ZIP code",
    "care_offerings": "Care offerings",
    "administrator": "Administrator",
}

STATUS_COPY = {
    ("pending", "not_executed"): ("Needs your decision", "🟠"),
    ("approved", "not_executed"): ("Approved — ready to apply", "🟢"),
    ("approved", "in_progress"): ("Applying to CRM…", "🔵"),
    ("approved", "succeeded"): ("Applied to CRM", "✅"),
    ("approved", "failed"): ("Approved, but apply failed", "🔴"),
    ("approved", "partial"): ("Partly applied — needs attention", "🟡"),
    ("rejected", "not_executed"): ("Rejected", "⚪"),
    ("pending", "failed"): ("Needs another look", "🟠"),
}


def _loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _fmt_money(value: Any) -> str:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"${amount:,.0f}"


def _label(field: str) -> str:
    return FIELD_LABELS.get(field, field.replace("_", " ").title())


def _facility_name(row) -> str:
    evidence = _loads(row["website_evidence"], {})
    if evidence.get("name"):
        return str(evidence["name"])
    current = _loads(row["current_values"], {})
    if isinstance(current, dict) and current.get("name"):
        return str(current["name"])
    return f"Item #{row['id']}"


def _action_meta(action_type: str) -> dict[str, str]:
    return ACTION_COPY.get(
        action_type,
        {
            "label": action_type.replace("_", " ").title(),
            "verb": action_type,
            "blurb": "Review this suggested change carefully.",
        },
    )


def _status_badge(row) -> tuple[str, str]:
    key = (row["review_status"], row["execution_status"])
    if key in STATUS_COPY:
        return STATUS_COPY[key]
    return (f"{row['review_status']} / {row['execution_status']}", "•")


def _human_changes(action_type: str, changes: dict[str, Any], current: dict[str, Any]) -> list[str]:
    lines: list[str] = []

    if action_type == "create_account":
        payload = changes.get("create_account") or {}
        lines.append(f"Create **{payload.get('name', 'a new facility')}** under Bellhaven.")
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
            f"Keep the existing CRM record for history "
            f"({current.get('name') or current.get('account_id') or 'current account'})."
        )
        lines.append(
            f"Create a new active record under Bellhaven named "
            f"**{payload.get('name', 'the website facility')}**."
        )
        lines.append("Link the old record to the new one for ownership tracking.")
        lines.append("Do not erase revenue or unpaid balances on the old record.")
        return lines

    update = changes.get("update_account") or {}
    fields = update.get("fields") or {}
    if action_type == "mark_duplicate":
        survivor = changes.get("survivor_account_id") or "the main record"
        lines.append("Mark this CRM record as **Inactive**.")
        lines.append(f"Point it to the surviving record (`{survivor}`).")
        return lines

    if action_type == "needs_review":
        lines.append("Set status to **Needs Review**.")
        if fields.get("note"):
            lines.append(f"Add note: {fields['note']}")
        return lines

    for key, new_value in fields.items():
        old_value = current.get(key)
        if _values_equivalent(key, old_value, new_value):
            continue
        if key == "parent_id":
            lines.append(
                f"Change parent company from "
                f"**{current.get('parent_name') or old_value or 'none'}** "
                f"to **Bellhaven Senior Living**."
            )
        elif key == "status":
            lines.append(f"Change status from **{old_value or '—'}** to **{new_value}**.")
        else:
            lines.append(
                f"Change {_label(key).lower()} from **{old_value or '—'}** to **{new_value}**."
            )
    return lines or ["No field-level changes listed."]


def _values_equivalent(key: str, old_value: Any, new_value: Any) -> bool:
    if old_value is None and new_value is None:
        return True
    if key in {"billing_zip", "zip"}:
        old_digits = "".join(ch for ch in str(old_value or "") if ch.isdigit())[:5]
        new_digits = "".join(ch for ch in str(new_value or "") if ch.isdigit())[:5]
        return old_digits == new_digits and bool(old_digits)
    if key == "parent_id":
        return str(old_value or "") == str(new_value or "")
    return str(old_value or "").strip().casefold() == str(new_value or "").strip().casefold()


def _plain_rationale(raw: str) -> str:
    text = (raw or "").strip()
    replacements = [
        ("classification=confident_match", "We are confident this is the same facility"),
        ("classification=potential_duplicates", "Several CRM records may be the same facility"),
        ("classification=unmatched_facility", "No matching CRM facility was found"),
        ("classification=ambiguous_match", "The match is uncertain"),
        ("identity=high", "identity looks strong"),
        ("identity=medium", "identity is only moderately clear"),
        ("identity=none", "identity could not be established"),
        ("exact_normalized_street_and_zip", "same street and ZIP"),
        ("phone_exact", "same phone number"),
        ("name_similarity", "similar name"),
        ("crm_billing_is_po_box", "CRM currently has a PO Box"),
        ("CHOW required because lifetime_revenue>0 and outstanding_ar>0.",
         "CHOW is required because there is past revenue and an unpaid balance."),
    ]
    for src, dst in replacements:
        text = text.replace(src, dst)
    # Soften leftover technical crumbs.
    text = text.replace(";", ". ")
    text = text.replace("_", " ")
    return text


def get_db() -> Database:
    if "db" not in st.session_state:
        st.session_state.db = Database(DEFAULT_DB_PATH)
    return st.session_state.db


def inject_styles() -> None:
    st.markdown(
        """
        <style>
          .block-container { padding-top: 1.4rem; padding-bottom: 3rem; max-width: 1100px; }
          div[data-testid="stMetricValue"] { font-size: 1.6rem; }
          .review-card {
            border: 1px solid #e6e2d8;
            background: #fffdf8;
            border-radius: 14px;
            padding: 1.1rem 1.2rem 0.4rem;
            margin-bottom: 0.8rem;
          }
          .muted { color: #6d6a5e; font-size: 0.95rem; }
          .pill {
            display: inline-block;
            border-radius: 999px;
            padding: 0.15rem 0.7rem;
            background: #efe8d2;
            color: #5b4d1e;
            font-size: 0.85rem;
            margin-right: 0.35rem;
          }
          .compare-table td, .compare-table th {
            padding: 0.35rem 0.55rem;
            border-bottom: 1px solid #eee8dc;
            vertical-align: top;
          }
          .compare-table th { color: #6d6a5e; font-weight: 600; text-align: left; }
          .diff-new { color: #1f6b45; font-weight: 600; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_summary(db: Database) -> None:
    counts = db.proposal_counts()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Waiting for you", counts["pending"])
    c2.metric("Approved", counts["approved"])
    c3.metric("Rejected", counts["rejected"])
    c4.metric("Applied to CRM", counts["succeeded"])


def comparison_table(website: dict[str, Any], crm: dict[str, Any]) -> None:
    rows = [
        ("Facility name", website.get("name"), crm.get("name")),
        (
            "Address",
            ", ".join(
                str(x)
                for x in [
                    website.get("street"),
                    website.get("city"),
                    website.get("state"),
                    website.get("zip"),
                ]
                if x
            )
            or "—",
            ", ".join(
                str(x)
                for x in [
                    crm.get("billing_street"),
                    crm.get("billing_city"),
                    crm.get("billing_state"),
                    crm.get("billing_zip"),
                ]
                if x
            )
            or "—",
        ),
        ("Phone", website.get("phone") or "—", crm.get("phone") or "—"),
        (
            "Care",
            ", ".join(website.get("care_offerings") or []) or "—",
            crm.get("care_type") or "—",
        ),
        ("Parent company", "Bellhaven Senior Living", crm.get("parent_name") or "—"),
        ("Administrator", website.get("administrator") or "—", "—"),
        ("CRM status", "—", crm.get("status") or "—"),
    ]

    html = [
        '<table class="compare-table" width="100%">',
        "<tr><th></th><th>Website</th><th>CRM today</th></tr>",
    ]
    for label, web, crm_val in rows:
        web_s = str(web or "—")
        crm_s = str(crm_val or "—")
        web_cell = f'<td class="diff-new">{web_s}</td>' if web_s != crm_s else f"<td>{web_s}</td>"
        html.append(f"<tr><th>{label}</th>{web_cell}<td>{crm_s}</td></tr>")
    html.append("</table>")
    st.markdown("\n".join(html), unsafe_allow_html=True)


def render_card(row, db: Database) -> None:
    proposal_id = int(row["id"])
    action = row["action_type"]
    meta = _action_meta(action)
    website = _loads(row["website_evidence"], {})
    current = _loads(row["current_values"], {})
    if not isinstance(current, dict):
        current = {}
    changes = _loads(row["proposed_changes"], {})
    financial = _loads(row["financial_implications"], None)
    detail = _loads(row["execution_detail"], {})
    status_text, status_icon = _status_badge(row)

    st.markdown('<div class="review-card">', unsafe_allow_html=True)
    top_l, top_r = st.columns([3, 1])
    with top_l:
        st.subheader(_facility_name(row))
        st.markdown(
            f'<span class="pill">{meta["label"]}</span>'
            f'<span class="muted">{status_icon} {status_text}</span>',
            unsafe_allow_html=True,
        )
    with top_r:
        st.caption(f"Review item #{proposal_id}")

    st.write(meta["blurb"])
    st.markdown(f"**Recommended action:** {meta['verb']}")

    change_lines = _human_changes(action, changes, current)
    for line in change_lines:
        st.markdown(f"- {line}")

    if financial and any(
        financial.get(k) not in (None, "", 0, 0.0)
        for k in (
            "lifetime_revenue",
            "outstanding_ar",
            "loser_lifetime_revenue",
            "loser_outstanding_ar",
        )
    ):
        st.markdown("**Money to consider**")
        m1, m2 = st.columns(2)
        m1.write(
            f"Lifetime revenue: "
            f"{_fmt_money(financial.get('lifetime_revenue', financial.get('loser_lifetime_revenue')))}"
        )
        m2.write(
            f"Outstanding balance: "
            f"{_fmt_money(financial.get('outstanding_ar', financial.get('loser_outstanding_ar')))}"
        )
        if financial.get("rule"):
            rule = str(financial["rule"]).replace("_", " ")
            st.caption(f"Why this path: {rule}")

    with st.expander("Compare website vs CRM", expanded=True):
        if action == "create_account":
            st.info("There is no matching CRM facility yet. The left side is what we would add.")
            comparison_table(website, {})
        elif action == "needs_review":
            st.warning("This item exists in CRM, but was not found on the website.")
            comparison_table(website or {}, current)
        else:
            comparison_table(website, current)
        if row["source_url"] or website.get("source_url"):
            url = row["source_url"] or website.get("source_url")
            st.markdown(f"🌐 [Open website listing]({url})")

    with st.expander("Why we suggested this", expanded=False):
        st.write(_plain_rationale(row["match_rationale"]))

    if row["decision_note"]:
        st.info(row["decision_note"])

    disabled_decision = row["review_status"] != "pending" or row["execution_status"] == "succeeded"
    disabled_execute = (
        row["review_status"] != "approved"
        or row["execution_status"] in {"succeeded", "in_progress"}
    )

    b1, b2, b3 = st.columns([1, 1, 1.4])
    with b1:
        if st.button(
            "Looks good",
            key=f"approve_{proposal_id}",
            type="primary",
            disabled=disabled_decision,
            use_container_width=True,
        ):
            try:
                ProposalExecutor(db=db).approve(proposal_id, note="Approved in review UI")
                st.success("Marked as approved. You can apply it to the CRM next.")
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))
    with b2:
        if st.button(
            "Reject",
            key=f"reject_{proposal_id}",
            disabled=disabled_decision,
            use_container_width=True,
        ):
            try:
                ProposalExecutor(db=db).reject(proposal_id, note="Rejected in review UI")
                st.warning("Rejected. Nothing will be changed in the CRM.")
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(str(exc))
    with b3:
        if st.button(
            "Apply to CRM",
            key=f"exec_{proposal_id}",
            disabled=disabled_execute,
            use_container_width=True,
            help="This writes to the live CRM after a fresh safety check.",
        ):
            with st.spinner("Checking live CRM data and applying…"):
                try:
                    result = ProposalExecutor(db=db).execute(proposal_id)
                    if result.ok:
                        st.success("Done. The CRM has been updated.")
                    elif result.status == "partial":
                        st.warning(
                            "Partly finished. Please tell a technical teammate before retrying."
                        )
                        st.caption(result.message)
                    else:
                        st.error("Could not apply this change.")
                        st.caption(result.message)
                    st.rerun()
                except Exception as exc:  # noqa: BLE001
                    st.error(str(exc))

    with st.expander("Technical details (optional)", expanded=False):
        st.caption("For engineering support only.")
        st.write(
            {
                "proposal_id": proposal_id,
                "action_type": action,
                "account_ids": _loads(row["account_ids"], []),
                "fingerprint": row["fingerprint"],
                "review_status": row["review_status"],
                "execution_status": row["execution_status"],
            }
        )
        st.json(changes)
        if detail:
            st.json(detail)

    st.markdown("</div>", unsafe_allow_html=True)


def main() -> None:
    inject_styles()
    st.title("Facility review queue")
    st.write(
        "Review suggested CRM fixes one by one. "
        "**Looks good** only records your decision. "
        "**Apply to CRM** is what actually updates the system."
    )

    db = get_db()
    render_summary(db)

    proposals = db.list_proposals()
    action_options = {
        "All types": None,
        **{ _action_meta(a)["label"]: a for a in sorted({r["action_type"] for r in proposals}) },
    }
    status_options = {
        "Needs my decision": ("pending", None),
        "Approved (not applied yet)": ("approved", "not_executed"),
        "Applied to CRM": ("approved", "succeeded"),
        "Rejected": ("rejected", None),
        "Everything": (None, None),
    }

    f1, f2 = st.columns(2)
    with f1:
        status_choice = st.selectbox("Show", list(status_options.keys()), index=0)
    with f2:
        action_choice = st.selectbox("Change type", list(action_options.keys()), index=0)

    review_filter, exec_filter = status_options[status_choice]
    action_filter = action_options[action_choice]

    filtered = []
    for row in proposals:
        if action_filter and row["action_type"] != action_filter:
            continue
        if review_filter and row["review_status"] != review_filter:
            continue
        if exec_filter and row["execution_status"] != exec_filter:
            continue
        filtered.append(row)

    # Stable, people-friendly order: CHOW and parent fixes first, then duplicates, creates, etc.
    priority = {
        "chow_create_and_link": 0,
        "reparent_account": 1,
        "mark_duplicate": 2,
        "update_account": 3,
        "create_account": 4,
        "needs_review": 5,
        "manual_investigation": 6,
    }
    filtered.sort(key=lambda r: (priority.get(r["action_type"], 9), _facility_name(r).lower()))

    st.caption(f"Showing {len(filtered)} of {len(proposals)} items")
    if not filtered:
        st.success("Nothing in this view. Try “Needs my decision” or “Everything”.")
        return

    # Queue navigation for focused review.
    if "queue_index" not in st.session_state:
        st.session_state.queue_index = 0
    if st.session_state.queue_index >= len(filtered):
        st.session_state.queue_index = 0

    mode = st.radio(
        "How do you want to review?",
        ["One at a time", "All in a list"],
        horizontal=True,
    )

    if mode == "One at a time":
        idx = st.session_state.queue_index
        nav1, nav2, nav3 = st.columns([1, 2, 1])
        with nav1:
            if st.button("← Previous", disabled=idx <= 0, use_container_width=True):
                st.session_state.queue_index = max(0, idx - 1)
                st.rerun()
        with nav2:
            st.markdown(
                f"<div style='text-align:center;padding-top:0.45rem' class='muted'>"
                f"Item {idx + 1} of {len(filtered)}</div>",
                unsafe_allow_html=True,
            )
        with nav3:
            if st.button("Next →", disabled=idx >= len(filtered) - 1, use_container_width=True):
                st.session_state.queue_index = min(len(filtered) - 1, idx + 1)
                st.rerun()
        render_card(filtered[idx], db)
    else:
        for row in filtered:
            render_card(row, db)


if __name__ == "__main__":
    main()
