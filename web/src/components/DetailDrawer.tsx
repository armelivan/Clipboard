import { actionTone, money } from "../copy";
import type { Proposal } from "../types";

interface Props {
  proposal: Proposal | null;
  onClose: () => void;
  onApprove: (id: number) => void;
  onReject: (id: number) => void;
  onApply: (id: number) => void;
  busy: boolean;
  busyMessage?: string | null;
}

function cell(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return value.join(", ") || "—";
  return String(value);
}

function proposedFields(proposal: Proposal): Set<string> {
  const fields = new Set<string>();
  const changes = proposal.proposed_changes || {};
  const update = (changes.update_account as { fields?: Record<string, unknown> } | undefined)
    ?.fields;
  if (update) {
    for (const key of Object.keys(update)) fields.add(key);
  }
  if (changes.create_account || proposal.action_type === "create_account") {
    fields.add("name");
    fields.add("billing_street");
    fields.add("billing_city");
    fields.add("billing_state");
    fields.add("billing_zip");
    fields.add("phone");
    fields.add("care_type");
    fields.add("parent_id");
  }
  if (proposal.action_type === "chow_create_and_link") {
    fields.add("name");
    fields.add("parent_id");
    fields.add("billing_street");
    fields.add("billing_city");
    fields.add("billing_state");
    fields.add("billing_zip");
  }
  if (proposal.action_type === "reparent_account") {
    fields.add("parent_id");
  }
  if (proposal.action_type === "mark_duplicate" || proposal.action_type === "needs_review") {
    fields.add("status");
  }
  return fields;
}

function parentsAligned(crmParentName: unknown): boolean {
  const text = String(crmParentName || "")
    .toLowerCase()
    .replace(/\(parent account\)/g, "")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
  return text === "bellhaven senior living" || text.startsWith("bellhaven senior living");
}

type CompareRow = {
  label: string;
  web: unknown;
  crm: unknown;
  changing: boolean;
};

export function DetailDrawer({
  proposal,
  onClose,
  onApprove,
  onReject,
  onApply,
  busy,
  busyMessage,
}: Props) {
  if (!proposal) return null;

  const applying = Boolean(busyMessage?.toLowerCase().includes("apply"));
  const approving = Boolean(busyMessage?.toLowerCase().includes("approv"));
  const rejecting = Boolean(busyMessage?.toLowerCase().includes("reject"));

  const website = proposal.website_evidence || {};
  const crm = proposal.current_values || {};
  const fields = proposedFields(proposal);
  const canDecide = proposal.review_status === "pending";
  const canApply =
    proposal.review_status === "approved" &&
    !["succeeded", "in_progress"].includes(proposal.execution_status);

  const rows: CompareRow[] = [
    {
      label: "Facility name",
      web: website.name,
      crm: crm.name,
      changing: fields.has("name"),
    },
    {
      label: "Address",
      web: [website.street, website.city, website.state, website.zip]
        .filter(Boolean)
        .join(", "),
      crm: [crm.billing_street, crm.billing_city, crm.billing_state, crm.billing_zip]
        .filter(Boolean)
        .join(", "),
      changing:
        fields.has("billing_street") ||
        fields.has("billing_city") ||
        fields.has("billing_state") ||
        fields.has("billing_zip"),
    },
    {
      label: "Phone",
      web: website.phone,
      crm: crm.phone,
      changing: fields.has("phone"),
    },
    {
      label: "Care",
      web: website.care_offerings,
      crm: crm.care_type,
      changing: fields.has("care_type"),
    },
    {
      label: "Parent company",
      web: "Bellhaven Senior Living",
      crm: crm.parent_name,
      changing: fields.has("parent_id"),
    },
    {
      label: "Administrator",
      web: website.administrator,
      crm: "—",
      changing: false,
    },
    {
      label: "CRM status",
      web: "—",
      crm: crm.status,
      changing: fields.has("status"),
    },
  ];

  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside
        className="drawer"
        role="dialog"
        aria-label="Proposal details"
        aria-busy={busy}
      >
        <button type="button" className="btn" onClick={onClose} disabled={busy}>
          Close
        </button>
        <h2 style={{ marginTop: 12 }}>{proposal.facility_name}</h2>
        <span className={`pill ${actionTone(proposal.action_type)}`}>
          {proposal.action_label}
        </span>
        <p style={{ color: "var(--muted)" }}>{proposal.action_blurb}</p>
        <p>
          <strong>Recommended:</strong> {proposal.action_verb}
        </p>

        <ul className="changes">
          {proposal.change_lines.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>

        {(Number(proposal.lifetime_revenue) > 0 ||
          Number(proposal.outstanding_ar) > 0) && (
          <p className="money-flag">
            Lifetime revenue {money(proposal.lifetime_revenue)} · Outstanding{" "}
            {money(proposal.outstanding_ar)}
          </p>
        )}

        {busy && busyMessage && (
          <div className="drawer-busy" role="status" aria-live="polite">
            <span className="spinner" aria-hidden="true" />
            <div>
              <strong>Working…</strong>
              <p>{busyMessage}</p>
            </div>
          </div>
        )}

        <div className="actions">
          <button
            type="button"
            className={`btn primary${approving ? " working" : ""}`}
            disabled={!canDecide || busy}
            onClick={() => onApprove(proposal.id)}
          >
            {approving ? (
              <>
                <span className="spinner spinner-light" aria-hidden="true" />
                Approving…
              </>
            ) : (
              "Looks good"
            )}
          </button>
          <button
            type="button"
            className={`btn danger${rejecting ? " working" : ""}`}
            disabled={!canDecide || busy}
            onClick={() => onReject(proposal.id)}
          >
            {rejecting ? (
              <>
                <span className="spinner" aria-hidden="true" />
                Rejecting…
              </>
            ) : (
              "Reject"
            )}
          </button>
          <button
            type="button"
            className={`btn${applying ? " primary working" : ""}`}
            disabled={!canApply || busy}
            onClick={() => onApply(proposal.id)}
            title="Writes to the live CRM after a safety check"
          >
            {applying ? (
              <>
                <span className="spinner spinner-light" aria-hidden="true" />
                Applying…
              </>
            ) : (
              "Apply to CRM"
            )}
          </button>
        </div>

        <h3>Compare website vs CRM</h3>
        <p className="compare-hint">
          Green = included in this proposed CRM change. Other differences are informational
          only.
        </p>
        <table className="compare">
          <thead>
            <tr>
              <th></th>
              <th>Website</th>
              <th>CRM today</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const webText = cell(row.web);
              const crmText = cell(row.crm);
              const looksDifferent =
                row.label === "Parent company"
                  ? !parentsAligned(crm.parent_name)
                  : webText !== crmText;
              return (
                <tr key={row.label}>
                  <th>{row.label}</th>
                  <td
                    className={
                      row.changing ? "new" : looksDifferent ? "diff" : undefined
                    }
                  >
                    {webText}
                  </td>
                  <td>{crmText}</td>
                </tr>
              );
            })}
          </tbody>
        </table>

        {proposal.source_url && (
          <p>
            <a href={proposal.source_url} target="_blank" rel="noreferrer">
              Open website listing
            </a>
          </p>
        )}

        {proposal.decision_note && (
          <p style={{ color: "var(--muted)" }}>{proposal.decision_note}</p>
        )}

        <details className="tech">
          <summary>Why we suggested this</summary>
          <p>{proposal.match_rationale}</p>
        </details>

        <details className="tech">
          <summary>Technical details</summary>
          <pre style={{ whiteSpace: "pre-wrap", fontSize: 11 }}>
            {JSON.stringify(
              {
                id: proposal.id,
                action_type: proposal.action_type,
                account_ids: proposal.account_ids,
                fingerprint: proposal.fingerprint,
                review_status: proposal.review_status,
                execution_status: proposal.execution_status,
                proposed_changes: proposal.proposed_changes,
                execution_detail: proposal.execution_detail,
              },
              null,
              2,
            )}
          </pre>
        </details>
      </aside>
    </>
  );
}
