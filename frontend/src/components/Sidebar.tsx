import type { RunSummary } from "../types";
import { statusLabel } from "../lib/format";

interface SidebarProps {
  runs: RunSummary[];
  activeId: string | null;
  loading: boolean;
  error: string | null;
  open: boolean;
  onNew: () => void;
  onSelect: (threadId: string) => void;
  onClose: () => void;
}

function createdLabel(createdAt: string): string {
  const date = new Date(createdAt);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("en", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}

export function Sidebar({
  runs,
  activeId,
  loading,
  error,
  open,
  onNew,
  onSelect,
  onClose,
}: SidebarProps) {
  return (
    <aside
      id="run-history"
      className={`sidebar${open ? " is-open" : ""}`}
      aria-label="Run history"
    >
      <div className="sidebar-top">
        <button type="button" className="sidebar-new" onClick={onNew}>
          <span className="sidebar-new-mark" aria-hidden="true">
            +
          </span>
          New chat
        </button>
        <button
          type="button"
          className="sidebar-close"
          onClick={onClose}
          aria-label="Close run history"
        >
          ×
        </button>
      </div>

      <p className="sidebar-label">Previous runs</p>
      {error && (
        <p className="sidebar-note" role="alert">
          {error}
        </p>
      )}
      <nav className="sidebar-list" aria-label="Previous runs">
        {runs.length === 0 ? (
          <p className="sidebar-empty">
            {loading ? "Loading runs…" : "No runs yet."}
          </p>
        ) : (
          runs.map((run) => {
            const active = run.thread_id === activeId;
            const created = createdLabel(run.created_at);
            return (
              <button
                key={run.thread_id}
                type="button"
                className={`sidebar-item${active ? " is-active" : ""}`}
                onClick={() => onSelect(run.thread_id)}
                aria-current={active ? "true" : undefined}
                title={
                  created
                    ? `${run.role} · ${run.location} · ${created}`
                    : `${run.role} · ${run.location}`
                }
              >
                <span className="sidebar-role">{run.role}</span>
                <span className="sidebar-place">{run.location}</span>
                <span
                  className={`status-chip sidebar-status status-${run.status}`}
                >
                  {statusLabel(run.status)}
                </span>
              </button>
            );
          })
        )}
      </nav>
    </aside>
  );
}
