export type WorkflowColumn =
  | "needs_decision"
  | "approved"
  | "applied"
  | "rejected"
  | "needs_attention";

export type ActionType =
  | "create_account"
  | "update_account"
  | "reparent_account"
  | "chow_create_and_link"
  | "mark_duplicate"
  | "needs_review"
  | "manual_investigation"
  | string;

export interface Proposal {
  id: number;
  action_type: ActionType;
  action_label: string;
  action_verb: string;
  action_blurb: string;
  facility_name: string;
  review_status: string;
  execution_status: string;
  workflow_column: WorkflowColumn;
  account_ids: string[];
  source_url?: string | null;
  match_rationale: string;
  decision_note?: string | null;
  fingerprint: string;
  match_run_id?: number | null;
  created_at?: string;
  updated_at?: string;
  website_evidence: Record<string, unknown>;
  current_values: Record<string, unknown>;
  proposed_changes: Record<string, unknown>;
  change_lines: string[];
  financial_implications?: Record<string, unknown> | null;
  lifetime_revenue?: number | null;
  outstanding_ar?: number | null;
  execution_detail?: Record<string, unknown>;
}

export interface ProposalListResponse {
  summary: Record<string, number>;
  proposals: Proposal[];
}

export interface BulkResult {
  id: number;
  ok: boolean;
  status: string;
  message: string;
  proposal?: Proposal | null;
}

export type ViewMode = "list" | "board";
