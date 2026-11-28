import type { BulkResult, Proposal, ProposalListResponse } from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = body.detail || JSON.stringify(body);
    } catch {
      /* ignore */
    }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

export function fetchProposals(params?: {
  action_type?: string;
  workflow_column?: string;
  q?: string;
}): Promise<ProposalListResponse> {
  const search = new URLSearchParams();
  if (params?.action_type) search.set("action_type", params.action_type);
  if (params?.workflow_column) search.set("workflow_column", params.workflow_column);
  if (params?.q) search.set("q", params.q);
  const qs = search.toString();
  return request(`/api/proposals${qs ? `?${qs}` : ""}`);
}

export function approveProposal(id: number): Promise<{ proposal: Proposal }> {
  return request(`/api/proposals/${id}/approve`, {
    method: "POST",
    body: JSON.stringify({ note: "Approved in review board" }),
  });
}

export function rejectProposal(id: number): Promise<{ proposal: Proposal }> {
  return request(`/api/proposals/${id}/reject`, {
    method: "POST",
    body: JSON.stringify({ note: "Rejected in review board" }),
  });
}

export function applyProposal(id: number): Promise<{
  ok: boolean;
  status: string;
  message: string;
  proposal?: Proposal | null;
}> {
  return request(`/api/proposals/${id}/apply`, { method: "POST" });
}

export function bulkDecision(
  ids: number[],
  decision: "approve" | "reject" | "apply",
): Promise<{ results: BulkResult[]; ok_count: number; fail_count: number }> {
  return request("/api/proposals/bulk", {
    method: "POST",
    body: JSON.stringify({ ids, decision }),
  });
}
