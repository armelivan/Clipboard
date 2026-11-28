interface Props {
  count: number;
  onApprove: () => void;
  onReject: () => void;
  onApply: () => void;
  onClear: () => void;
  busy: boolean;
  busyMessage?: string | null;
}

export function BulkActionBar({
  count,
  onApprove,
  onReject,
  onApply,
  onClear,
  busy,
  busyMessage,
}: Props) {
  if (count === 0) return null;

  const applying = Boolean(busyMessage?.toLowerCase().includes("apply"));
  const approving = Boolean(busyMessage?.toLowerCase().includes("approv"));
  const rejecting = Boolean(busyMessage?.toLowerCase().includes("reject"));

  return (
    <div className="bulk-bar" role="region" aria-label="Bulk actions" aria-busy={busy}>
      <div>
        <strong>{count}</strong> selected
        {busy && busyMessage ? (
          <span className="bulk-busy">
            <span className="spinner spinner-light" aria-hidden="true" />
            {busyMessage}
          </span>
        ) : null}
      </div>
      <div className="actions">
        <button type="button" className="btn ghost" disabled={busy} onClick={onClear}>
          Clear
        </button>
        <button type="button" className="btn ghost" disabled={busy} onClick={onReject}>
          {rejecting ? "Rejecting…" : "Reject"}
        </button>
        <button type="button" className="btn ghost" disabled={busy} onClick={onApprove}>
          {approving ? "Approving…" : "Approve"}
        </button>
        <button
          type="button"
          className="btn ghost primary"
          disabled={busy}
          onClick={onApply}
          title="Only approved items will be applied"
        >
          {applying ? (
            <>
              <span className="spinner" aria-hidden="true" />
              Applying…
            </>
          ) : (
            "Apply to CRM"
          )}
        </button>
      </div>
    </div>
  );
}
