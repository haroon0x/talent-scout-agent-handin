import type { Health } from "../types";

interface TopBarProps {
  health: Health | null;
  healthError: boolean;
  canReset: boolean;
  onNew: () => void;
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
}

function modelLabel(health: Health | null): string {
  if (!health) return "Checking";
  if (!health.llm_ready) return "Key missing";
  return health.model ? `${health.provider} · ${health.model}` : health.provider;
}

function modelTitle(health: Health | null): string {
  if (!health) return "Checking provider configuration";
  if (!health.llm_ready) {
    return `No usable ${health.provider} credentials were found on the server.`;
  }
  return `${health.provider} · ${health.model ?? "default model"}`;
}

function SearchLabel(health: Health | null): string {
  if (!health) return "Checking";
  return health.search_ready ? "Ready" : "Offline";
}

export function TopBar({
  health,
  healthError,
  canReset,
  onNew,
  sidebarOpen,
  onToggleSidebar,
}: TopBarProps) {
  const modelValue = healthError ? "Unavailable" : modelLabel(health);
  const searchValue = healthError ? "Unavailable" : SearchLabel(health);
  const searchReady = Boolean(health?.search_ready) && !healthError;
  const modelReady = Boolean(health?.llm_ready) && !healthError;

  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          type="button"
          className="sidebar-toggle"
          onClick={onToggleSidebar}
          aria-label="Toggle run history"
          aria-controls="run-history"
          aria-expanded={sidebarOpen}
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M2.5 4h11M2.5 8h11M2.5 12h11" />
          </svg>
        </button>
        <a className="brand" href="/" aria-label="Talent Market Scout home">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 32 32" role="presentation">
              <circle cx="16" cy="16" r="10.5" />
              <path d="M16 2.5v6M16 23.5v6M2.5 16h6M23.5 16h6" />
              <path d="M16 10.5l1.6 3.9 3.9 1.6-3.9 1.6-1.6 3.9-1.6-3.9-3.9-1.6 3.9-1.6z" />
            </svg>
          </span>
          <span className="brand-copy">
            <span className="brand-name">Talent Market Scout</span>
            <span className="brand-sub">Market briefs in chat</span>
          </span>
        </a>
      </div>

      <div className="topbar-right">
        <div className="health" role="status" aria-live="polite">
          <span
            className={`health-item${modelReady ? " is-ready" : " is-off"}`}
            title={healthError ? "Health check unavailable" : modelTitle(health)}
          >
            <span className="health-dot" aria-hidden="true" />
            <span className="health-key">Model</span>
            <span className="health-value">{modelValue}</span>
          </span>
          <span
            className={`health-item${searchReady ? " is-ready" : " is-off"}`}
            title={
              healthError
                ? "Health check unavailable"
                : searchReady
                  ? "A web search provider is configured."
                  : "No web search provider key is configured."
            }
          >
            <span className="health-dot" aria-hidden="true" />
            <span className="health-key">Search</span>
            <span className="health-value">{searchValue}</span>
          </span>
        </div>

        {canReset && (
          <button type="button" className="text-button topbar-new" onClick={onNew}>
            New chat
          </button>
        )}
      </div>
    </header>
  );
}
