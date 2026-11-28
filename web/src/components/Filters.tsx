import { ACTION_FILTERS } from "../copy";
import type { ViewMode } from "../types";

interface Props {
  view: ViewMode;
  onViewChange: (view: ViewMode) => void;
  actionType: string;
  onActionTypeChange: (value: string) => void;
  query: string;
  onQueryChange: (value: string) => void;
}

export function Filters({
  view,
  onViewChange,
  actionType,
  onActionTypeChange,
  query,
  onQueryChange,
}: Props) {
  return (
    <div className="toolbar">
      <div className="seg" role="group" aria-label="View">
        <button
          type="button"
          className={view === "list" ? "active" : ""}
          onClick={() => onViewChange("list")}
        >
          List
        </button>
        <button
          type="button"
          className={view === "board" ? "active" : ""}
          onClick={() => onViewChange("board")}
        >
          Board
        </button>
      </div>

      <select
        value={actionType}
        onChange={(e) => onActionTypeChange(e.target.value)}
        aria-label="Change type"
      >
        {ACTION_FILTERS.map((opt) => (
          <option key={opt.id || "all"} value={opt.id}>
            {opt.label}
          </option>
        ))}
      </select>

      <input
        type="search"
        placeholder="Search facility name"
        value={query}
        onChange={(e) => onQueryChange(e.target.value)}
        aria-label="Search facilities"
      />
    </div>
  );
}
