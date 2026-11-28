import { actionTone, money } from "../copy";
import type { Proposal } from "../types";

interface Props {
  proposal: Proposal;
  selected: boolean;
  onToggle: (id: number) => void;
  onOpen: (id: number) => void;
  compact?: boolean;
}

export function ProposalCard({ proposal, selected, onToggle, onOpen, compact }: Props) {
  const hasMoney =
    (proposal.lifetime_revenue ?? 0) > 0 || (proposal.outstanding_ar ?? 0) > 0;

  return (
    <article
      className={`card ${selected ? "selected" : ""}`}
      onClick={() => onOpen(proposal.id)}
    >
      <div className="card-top">
        <label onClick={(e) => e.stopPropagation()}>
          <input
            type="checkbox"
            checked={selected}
            onChange={() => onToggle(proposal.id)}
            aria-label={`Select ${proposal.facility_name}`}
          />
        </label>
        <div style={{ flex: 1, minWidth: 0 }}>
          <h3 title={proposal.facility_name}>{proposal.facility_name}</h3>
          <span className={`pill ${actionTone(proposal.action_type)}`}>
            {proposal.action_label}
          </span>
          {!compact && <p className="blurb">{proposal.action_blurb}</p>}
          {hasMoney && (
            <div className="money-flag">
              Rev {money(proposal.lifetime_revenue)} · AR {money(proposal.outstanding_ar)}
            </div>
          )}
        </div>
      </div>
    </article>
  );
}
