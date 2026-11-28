import { WORKFLOW_COLUMNS } from "../copy";
import type { WorkflowColumn } from "../types";

export function SummaryBar({ summary }: { summary: Record<string, number> }) {
  return (
    <section className="summary" aria-label="Queue summary">
      {WORKFLOW_COLUMNS.map((col) => (
        <div className="summary-card" key={col.id}>
          <div className="n">{summary[col.id as WorkflowColumn] ?? 0}</div>
          <div className="l">{col.title}</div>
        </div>
      ))}
    </section>
  );
}
