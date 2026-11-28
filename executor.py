"""Execute approved CRM proposals after fresh validation (no silent writes)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from crm_client import CrmApiError, CrmClient
from db.store import DEFAULT_DB_PATH, Database
from reconciliation import requires_chow

logger = logging.getLogger(__name__)


class ExecutionError(Exception):
    """Raised when a proposal cannot be executed safely."""


@dataclass
class ExecutionResult:
    proposal_id: int
    status: str
    message: str
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "succeeded"


def _loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def _comparable(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _fields_changed(expected: dict[str, Any], actual: dict[str, Any], keys: list[str]) -> list[str]:
    changed: list[str] = []
    for key in keys:
        if key not in expected:
            continue
        if _comparable(expected.get(key)) != _comparable(actual.get(key)):
            changed.append(
                f"{key}: proposed_basis={expected.get(key)!r} live={actual.get(key)!r}"
            )
    return changed


def _parse_detail(row) -> dict[str, Any]:
    detail = _loads(row["execution_detail"], {})
    return detail if isinstance(detail, dict) else {"raw": detail}


class ProposalExecutor:
    """Applies approved proposals through the CRM client."""

    def __init__(
        self,
        db: Optional[Database] = None,
        client: Optional[CrmClient] = None,
        db_path: Path = DEFAULT_DB_PATH,
    ) -> None:
        self.db = db or Database(db_path)
        self.client = client or CrmClient()
        self._owns_db = db is None

    def close(self) -> None:
        if self._owns_db:
            self.db.close()

    def approve(self, proposal_id: int, note: str = "") -> None:
        self.db.set_review_decision(proposal_id, "approved", decision_note=note or None)

    def reject(self, proposal_id: int, note: str = "") -> None:
        self.db.set_review_decision(proposal_id, "rejected", decision_note=note or None)

    def execute(self, proposal_id: int) -> ExecutionResult:
        row = self.db.get_proposal(proposal_id)
        if row is None:
            raise ExecutionError(f"Proposal {proposal_id} not found")

        if row["review_status"] != "approved":
            return ExecutionResult(
                proposal_id,
                "failed",
                f"Refusing execution: review_status={row['review_status']}",
            )
        if row["execution_status"] == "succeeded":
            return ExecutionResult(
                proposal_id,
                "succeeded",
                "Already executed successfully; skipping repeat",
                detail=_parse_detail(row),
            )
        if row["execution_status"] == "in_progress":
            return ExecutionResult(
                proposal_id,
                "failed",
                "Execution already in progress",
                detail=_parse_detail(row),
            )

        action = row["action_type"]
        changes = _loads(row["proposed_changes"], {})
        current_values = _loads(row["current_values"], {})
        prior_detail = _parse_detail(row)

        self.db.set_execution_status(
            proposal_id,
            "in_progress",
            execution_detail={**prior_detail, "phase": "starting"},
        )

        try:
            if action == "create_account":
                result = self._execute_create(proposal_id, changes, prior_detail)
            elif action in {"update_account", "reparent_account", "needs_review", "mark_duplicate"}:
                result = self._execute_update(
                    proposal_id,
                    action,
                    changes,
                    current_values,
                    prior_detail,
                )
            elif action == "chow_create_and_link":
                result = self._execute_chow(
                    proposal_id,
                    changes,
                    current_values,
                    prior_detail,
                )
            elif action == "manual_investigation":
                result = ExecutionResult(
                    proposal_id,
                    "failed",
                    "manual_investigation proposals are not executable",
                )
            else:
                result = ExecutionResult(
                    proposal_id,
                    "failed",
                    f"Unsupported action_type: {action}",
                )

            # Stale proposals are reset to pending/not_executed by invalidate_proposal.
            if result.message.startswith("Invalidated"):
                return result

            self.db.set_execution_status(
                proposal_id,
                result.status if result.status in {"succeeded", "failed", "partial"} else "failed",
                execution_detail={**result.detail, "message": result.message},
            )
            return result
        except Exception as exc:  # noqa: BLE001
            logger.exception("Execution failed for proposal %s", proposal_id)
            detail = {**prior_detail, "error": str(exc)}
            self.db.set_execution_status(proposal_id, "failed", execution_detail=detail)
            return ExecutionResult(proposal_id, "failed", str(exc), detail=detail)

    # --- action handlers ----------------------------------------------------

    def _execute_create(
        self,
        proposal_id: int,
        changes: dict[str, Any],
        prior_detail: dict[str, Any],
    ) -> ExecutionResult:
        if prior_detail.get("created_account_id"):
            return ExecutionResult(
                proposal_id,
                "succeeded",
                "Create already completed earlier; treating as success",
                detail=prior_detail,
            )
        payload = dict((changes.get("create_account") or {}))
        if not payload:
            raise ExecutionError("create_account payload missing")
        created = self.client.create_account(payload)
        detail = {
            **prior_detail,
            "created_account_id": created.get("account_id"),
            "created_account": created,
        }
        return ExecutionResult(
            proposal_id,
            "succeeded",
            f"Created account {created.get('account_id')}",
            detail=detail,
        )

    def _execute_update(
        self,
        proposal_id: int,
        action: str,
        changes: dict[str, Any],
        current_values: dict[str, Any],
        prior_detail: dict[str, Any],
    ) -> ExecutionResult:
        update = changes.get("update_account") or {}
        account_id = update.get("account_id")
        fields = dict(update.get("fields") or {})
        if not account_id or not fields:
            raise ExecutionError("update_account requires account_id and fields")

        live = self.client.get_account(account_id)
        stale = self._detect_stale_for_update(action, current_values, live, fields)
        if stale:
            reason = "Invalidated before execution; CRM changed: " + "; ".join(stale)
            self.db.invalidate_proposal(proposal_id, reason)
            return ExecutionResult(proposal_id, "failed", reason, detail={"stale": stale})

        # Idempotent success if live already matches desired fields.
        already = [
            key
            for key, value in fields.items()
            if _comparable(live.get(key)) == _comparable(value)
        ]
        pending_fields = {k: v for k, v in fields.items() if k not in already}
        if not pending_fields:
            return ExecutionResult(
                proposal_id,
                "succeeded",
                "CRM already reflects proposed fields; no write needed",
                detail={**prior_detail, "noop": True, "account_id": account_id},
            )

        updated = self.client.update_account(account_id, pending_fields)
        return ExecutionResult(
            proposal_id,
            "succeeded",
            f"Updated account {account_id}",
            detail={
                **prior_detail,
                "account_id": account_id,
                "written_fields": pending_fields,
                "response": updated,
            },
        )

    def _execute_chow(
        self,
        proposal_id: int,
        changes: dict[str, Any],
        current_values: dict[str, Any],
        prior_detail: dict[str, Any],
    ) -> ExecutionResult:
        steps = changes.get("steps") or []
        if len(steps) < 2:
            raise ExecutionError("CHOW proposal missing create/link steps")

        create_step = next((s for s in steps if s.get("op") == "create_account"), None)
        link_step = next((s for s in steps if s.get("op") == "update_account"), None)
        if not create_step or not link_step:
            raise ExecutionError("CHOW proposal steps incomplete")

        old_account_id = link_step.get("account_id") or (current_values.get("account_id"))
        if not old_account_id:
            raise ExecutionError("CHOW old account id missing")

        live_old = self.client.get_account(old_account_id)

        # Financial precondition must still hold on the live record.
        if not requires_chow(live_old):
            reason = (
                "Invalidated before execution; live account no longer meets CHOW "
                f"rule (lifetime_revenue={live_old.get('lifetime_revenue')!r}, "
                f"outstanding_ar={live_old.get('outstanding_ar')!r})"
            )
            self.db.invalidate_proposal(proposal_id, reason)
            return ExecutionResult(
                proposal_id,
                "failed",
                reason,
                detail={"live_account": live_old},
            )

        stale_keys = [
            "name",
            "parent_id",
            "billing_street",
            "billing_city",
            "billing_state",
            "billing_zip",
            "status",
            "chow_current_account",
            "duplicate_of_account",
            "lifetime_revenue",
            "outstanding_ar",
        ]
        stale = _fields_changed(current_values, live_old, stale_keys)
        if stale:
            reason = "Invalidated before execution; CRM changed: " + "; ".join(stale)
            self.db.invalidate_proposal(proposal_id, reason)
            return ExecutionResult(proposal_id, "failed", reason, detail={"stale": stale})

        # Resume after partial create.
        created_id = prior_detail.get("created_account_id")
        if not created_id and live_old.get("chow_current_account"):
            created_id = live_old.get("chow_current_account")
            prior_detail = {
                **prior_detail,
                "created_account_id": created_id,
                "recovered_from_live_chow_link": True,
            }

        if not created_id:
            # Avoid creating a second successor: search for an existing matching child.
            payload = dict(create_step.get("payload") or {})
            existing = self._find_existing_chow_successor(payload, old_account_id)
            if existing:
                created_id = existing.get("account_id")
                prior_detail = {
                    **prior_detail,
                    "created_account_id": created_id,
                    "reused_existing_successor": True,
                    "created_account": existing,
                }
            else:
                created = self.client.create_account(payload)
                created_id = created.get("account_id")
                prior_detail = {
                    **prior_detail,
                    "created_account_id": created_id,
                    "created_account": created,
                }
                self.db.set_execution_status(
                    proposal_id,
                    "partial",
                    execution_detail={
                        **prior_detail,
                        "phase": "created_awaiting_link",
                    },
                )

        if not created_id:
            raise ExecutionError("CHOW create did not return account_id")

        # If link already present, succeed without rewriting other old fields.
        live_old = self.client.get_account(old_account_id)
        if live_old.get("chow_current_account") == created_id:
            return ExecutionResult(
                proposal_id,
                "succeeded",
                f"CHOW already linked {old_account_id} -> {created_id}",
                detail=prior_detail,
            )

        try:
            updated = self.client.update_account(
                old_account_id,
                {"chow_current_account": created_id},
            )
        except Exception as exc:  # noqa: BLE001
            detail = {
                **prior_detail,
                "phase": "created_awaiting_link",
                "link_error": str(exc),
            }
            self.db.set_execution_status(proposal_id, "partial", execution_detail=detail)
            return ExecutionResult(
                proposal_id,
                "partial",
                f"Created {created_id} but failed to link old account: {exc}",
                detail=detail,
            )

        return ExecutionResult(
            proposal_id,
            "succeeded",
            f"CHOW complete: old={old_account_id} current={created_id}",
            detail={**prior_detail, "link_response": updated, "phase": "complete"},
        )

    def _find_existing_chow_successor(
        self,
        payload: dict[str, Any],
        old_account_id: str,
    ) -> Optional[dict[str, Any]]:
        """Best-effort recovery to avoid duplicate CHOW creates on retry."""
        parent_id = payload.get("parent_id") or ""
        name = payload.get("name") or ""
        street = payload.get("billing_street") or ""
        if not parent_id or not name:
            return None
        try:
            candidates = self.client.get_all_accounts(parent_id=parent_id, q=name)
        except CrmApiError:
            return None
        for account in candidates:
            if account.get("account_id") == old_account_id:
                continue
            if (account.get("name") or "") != name:
                continue
            if street and (account.get("billing_street") or "") != street:
                continue
            # Prefer candidate-created rows when the API exposes the flag.
            return account
        return None

    def _detect_stale_for_update(
        self,
        action: str,
        current_values: dict[str, Any],
        live: dict[str, Any],
        fields: dict[str, Any],
    ) -> list[str]:
        # Basis snapshot may be nested for mark_duplicate (flat account snapshot).
        basis = current_values
        if "account_id" not in basis and isinstance(current_values.get("loser"), dict):
            basis = current_values["loser"]

        watch = [
            "name",
            "parent_id",
            "billing_street",
            "billing_city",
            "billing_state",
            "billing_zip",
            "phone",
            "status",
            "duplicate_of_account",
            "chow_current_account",
            "lifetime_revenue",
            "outstanding_ar",
            "note",
        ]
        changed = _fields_changed(basis, live, watch)

        # Reparent/CHOW decision integrity: if finances flipped into CHOW territory
        # for a direct reparent proposal, force re-review.
        if action == "reparent_account" and requires_chow(live):
            changed.append(
                "financial_rule_changed: live account now requires CHOW "
                f"(lifetime_revenue={live.get('lifetime_revenue')!r}, "
                f"outstanding_ar={live.get('outstanding_ar')!r})"
            )
        return changed


def execute_approved_proposal(
    proposal_id: int,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    client: Optional[CrmClient] = None,
) -> ExecutionResult:
    executor = ProposalExecutor(db_path=db_path, client=client)
    try:
        return executor.execute(proposal_id)
    finally:
        executor.close()
