import type { ActionType, WorkflowColumn } from "./types";

export const WORKFLOW_COLUMNS: { id: WorkflowColumn; title: string; hint: string }[] = [
  { id: "needs_decision", title: "Needs decision", hint: "Waiting for your review" },
  { id: "approved", title: "Approved", hint: "Ready to apply to CRM" },
  { id: "applied", title: "Applied", hint: "Written to the CRM" },
  { id: "rejected", title: "Rejected", hint: "No CRM change" },
  { id: "needs_attention", title: "Needs attention", hint: "Apply failed or partial" },
];

export const ACTION_FILTERS: { id: string; label: string }[] = [
  { id: "", label: "All change types" },
  { id: "chow_create_and_link", label: "Change of ownership" },
  { id: "reparent_account", label: "Fix parent company" },
  { id: "mark_duplicate", label: "Mark as duplicate" },
  { id: "update_account", label: "Update details" },
  { id: "create_account", label: "Add missing facility" },
  { id: "needs_review", label: "Needs investigation" },
  { id: "manual_investigation", label: "Manual review" },
];

export function money(value?: number | null): string {
  if (value === null || value === undefined) return "—";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(value);
}

export function actionTone(action: ActionType): string {
  switch (action) {
    case "chow_create_and_link":
      return "tone-chow";
    case "reparent_account":
      return "tone-parent";
    case "mark_duplicate":
      return "tone-dup";
    case "create_account":
      return "tone-create";
    case "needs_review":
    case "manual_investigation":
      return "tone-investigate";
    default:
      return "tone-update";
  }
}
