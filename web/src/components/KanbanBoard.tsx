import { WORKFLOW_COLUMNS } from "../copy";
import type { Proposal, WorkflowColumn } from "../types";
import { ProposalCard } from "./ProposalCard";

interface Props {
  proposals: Proposal[];
  selectedIds: Set<number>;
  onToggle: (id: number) => void;
  onOpen: (id: number) => void;
}

export function KanbanBoard({ proposals, selectedIds, onToggle, onOpen }: Props) {
  const byColumn = WORKFLOW_COLUMNS.reduce(
    (acc, col) => {
      acc[col.id] = proposals.filter((p) => p.workflow_column === col.id);
      return acc;
    },
    {} as Record<WorkflowColumn, Proposal[]>,
  );

  return (
    <section className="board" aria-label="Review board">
      {WORKFLOW_COLUMNS.map((col) => (
        <div className={`column ${col.id}`} key={col.id}>
          <header className="column-head">
            <h2>{col.title}</h2>
            <span className="n">{byColumn[col.id].length}</span>
          </header>
          <p className="hint">{col.hint}</p>
          {byColumn[col.id].length === 0 ? (
            <p className="meta" style={{ color: "var(--muted)" }}>
              None
            </p>
          ) : (
            byColumn[col.id].map((p) => (
              <ProposalCard
                key={p.id}
                proposal={p}
                selected={selectedIds.has(p.id)}
                onToggle={onToggle}
                onOpen={onOpen}
                compact
              />
            ))
          )}
        </div>
      ))}
    </section>
  );
}
