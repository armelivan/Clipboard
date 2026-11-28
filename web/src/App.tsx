import { useCallback, useEffect, useMemo, useState } from "react";
import {
  applyProposal,
  approveProposal,
  bulkDecision,
  fetchProposals,
  rejectProposal,
} from "./api";
import { BulkActionBar } from "./components/BulkActionBar";
import { DetailDrawer } from "./components/DetailDrawer";
import { Filters } from "./components/Filters";
import { KanbanBoard } from "./components/KanbanBoard";
import { ListView } from "./components/ListView";
import { SummaryBar } from "./components/SummaryBar";
import type { Proposal, ViewMode } from "./types";

const ACTION_PRIORITY: Record<string, number> = {
  chow_create_and_link: 0,
  reparent_account: 1,
  mark_duplicate: 2,
  update_account: 3,
  create_account: 4,
  needs_review: 5,
  manual_investigation: 6,
};

export default function App() {
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [summary, setSummary] = useState<Record<string, number>>({});
  const [view, setView] = useState<ViewMode>("list");
  const [actionType, setActionType] = useState("");
  const [query, setQuery] = useState("");
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [activeId, setActiveId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [busyMessage, setBusyMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  function startBusy(message: string) {
    setBusy(true);
    setBusyMessage(message);
    setError(null);
    setNotice(null);
  }

  function stopBusy() {
    setBusy(false);
    setBusyMessage(null);
  }

  const load = useCallback(async () => {
    setError(null);
    try {
      const data = await fetchProposals({
        action_type: actionType || undefined,
        q: query.trim() || undefined,
      });
      const sorted = [...data.proposals].sort((a, b) => {
        const pa = ACTION_PRIORITY[a.action_type] ?? 9;
        const pb = ACTION_PRIORITY[b.action_type] ?? 9;
        if (pa !== pb) return pa - pb;
        return a.facility_name.localeCompare(b.facility_name);
      });
      setProposals(sorted);
      setSummary(data.summary);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [actionType, query]);

  useEffect(() => {
    void load();
  }, [load]);

  const active = useMemo(
    () => proposals.find((p) => p.id === activeId) || null,
    [proposals, activeId],
  );

  function toggle(id: number) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAll(ids: number[]) {
    setSelectedIds((prev) => {
      const allSelected = ids.length > 0 && ids.every((id) => prev.has(id));
      if (allSelected) return new Set();
      return new Set(ids);
    });
  }

  async function runBulk(decision: "approve" | "reject" | "apply") {
    const ids = [...selectedIds];
    if (!ids.length) return;
    const labels = {
      approve: `Approving ${ids.length} selected…`,
      reject: `Rejecting ${ids.length} selected…`,
      apply: `Applying ${ids.length} to CRM… this can take a few seconds`,
    };
    startBusy(labels[decision]);
    try {
      const result = await bulkDecision(ids, decision);
      setNotice(
        `${decision}: ${result.ok_count} succeeded, ${result.fail_count} skipped/failed`,
      );
      setSelectedIds(new Set());
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      stopBusy();
    }
  }

  async function onApprove(id: number) {
    startBusy("Saving approval…");
    try {
      await approveProposal(id);
      setNotice(`Approved #${id}`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      stopBusy();
    }
  }

  async function onReject(id: number) {
    startBusy("Saving rejection…");
    try {
      await rejectProposal(id);
      setNotice(`Rejected #${id}`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      stopBusy();
    }
  }

  async function onApply(id: number) {
    startBusy("Applying to CRM… checking live data, then writing (can take a few seconds)");
    try {
      const result = await applyProposal(id);
      setNotice(result.ok ? `Applied: ${result.message}` : result.message);
      if (!result.ok) setError(result.message);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      stopBusy();
    }
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div>
          <h1>Facility review board</h1>
          <p>
            Review suggested CRM fixes. Approve first, then apply. Bulk apply only
            touches items you already approved.
          </p>
        </div>
      </header>

      <SummaryBar summary={summary} />
      <Filters
        view={view}
        onViewChange={setView}
        actionType={actionType}
        onActionTypeChange={setActionType}
        query={query}
        onQueryChange={setQuery}
      />

      {busy && busyMessage && (
        <div className="flash busy" role="status" aria-live="polite">
          <span className="spinner" aria-hidden="true" />
          {busyMessage}
        </div>
      )}
      {error && <div className="flash error">{error}</div>}
      {notice && !error && !busy && <div className="flash ok">{notice}</div>}

      <main className="main">
        {view === "list" ? (
          <ListView
            proposals={proposals}
            selectedIds={selectedIds}
            onToggle={toggle}
            onToggleAll={toggleAll}
            onOpen={setActiveId}
          />
        ) : (
          <KanbanBoard
            proposals={proposals}
            selectedIds={selectedIds}
            onToggle={toggle}
            onOpen={setActiveId}
          />
        )}
      </main>

      <BulkActionBar
        count={selectedIds.size}
        busy={busy}
        busyMessage={busyMessage}
        onApprove={() => void runBulk("approve")}
        onReject={() => void runBulk("reject")}
        onApply={() => void runBulk("apply")}
        onClear={() => setSelectedIds(new Set())}
      />

      <DetailDrawer
        proposal={active}
        onClose={() => setActiveId(null)}
        onApprove={(id) => void onApprove(id)}
        onReject={(id) => void onReject(id)}
        onApply={(id) => void onApply(id)}
        busy={busy}
        busyMessage={busyMessage}
      />
    </div>
  );
}
