import { actionTone, money } from "../copy";
import type { Proposal } from "../types";

interface Props {
  proposals: Proposal[];
  selectedIds: Set<number>;
  onToggle: (id: number) => void;
  onToggleAll: (ids: number[]) => void;
  onOpen: (id: number) => void;
}

export function ListView({
  proposals,
  selectedIds,
  onToggle,
  onToggleAll,
  onOpen,
}: Props) {
  const allIds = proposals.map((p) => p.id);
  const allSelected = allIds.length > 0 && allIds.every((id) => selectedIds.has(id));

  if (proposals.length === 0) {
    return <div className="empty">Nothing matches these filters.</div>;
  }

  return (
    <div className="list" role="table" aria-label="Proposal list">
      <div className="list-row" style={{ background: "var(--sidebar)", cursor: "default" }}>
        <label>
          <input
            type="checkbox"
            checked={allSelected}
            onChange={() => onToggleAll(allIds)}
            aria-label="Select all visible"
          />
        </label>
        <div className="meta">Facility</div>
        <div className="meta hide-sm">Change</div>
        <div className="meta hide-sm">Money</div>
        <div className="meta hide-sm">Status</div>
        <div />
      </div>
      {proposals.map((p) => {
        const hasMoney = (p.lifetime_revenue ?? 0) > 0 || (p.outstanding_ar ?? 0) > 0;
        return (
          <div
            key={p.id}
            className={`list-row ${selectedIds.has(p.id) ? "selected" : ""}`}
            onClick={() => onOpen(p.id)}
            role="row"
          >
            <label onClick={(e) => e.stopPropagation()}>
              <input
                type="checkbox"
                checked={selectedIds.has(p.id)}
                onChange={() => onToggle(p.id)}
                aria-label={`Select ${p.facility_name}`}
              />
            </label>
            <div>
              <div className="name">{p.facility_name}</div>
              <div className="meta">{p.action_verb}</div>
            </div>
            <div className="hide-sm">
              <span className={`pill ${actionTone(p.action_type)}`}>{p.action_label}</span>
            </div>
            <div className="hide-sm money-flag">
              {hasMoney
                ? `${money(p.lifetime_revenue)} / ${money(p.outstanding_ar)}`
                : "—"}
            </div>
            <div className="meta hide-sm">{columnLabel(p.workflow_column)}</div>
            <div aria-hidden>›</div>
          </div>
        );
      })}
    </div>
  );
}

function columnLabel(column: string): string {
  switch (column) {
    case "needs_decision":
      return "Needs decision";
    case "approved":
      return "Approved";
    case "applied":
      return "Applied";
    case "rejected":
      return "Rejected";
    case "needs_attention":
      return "Needs attention";
    default:
      return column;
  }
}
