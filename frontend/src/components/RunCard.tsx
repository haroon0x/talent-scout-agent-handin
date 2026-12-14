import {
  createContext,
  useContext,
  type PropsWithChildren,
  useState,
} from "react";
import type { RunResult } from "../types";
import { BriefView } from "./BriefView";
import { Timeline } from "./Timeline";
import { copyText } from "../lib/clipboard";
import { plural, statusLabel } from "../lib/format";

export interface RunActions {
  onNew: () => void;
  onAnswers: (answers: Record<string, string>) => void;
  answering: boolean;
  answerError: string | null;
}

const RunActionsContext = createContext<RunActions | null>(null);

export function RunActionsProvider({
  value,
  children,
}: PropsWithChildren<{ value: RunActions }>) {
  return (
    <RunActionsContext.Provider value={value}>
      {children}
    </RunActionsContext.Provider>
  );
}

function useRunActions(): RunActions {
  const actions = useContext(RunActionsContext);
  if (!actions) {
    throw new Error("RunCard must be rendered inside RunActionsProvider");
  }
  return actions;
}

function RunThread({ id }: { id: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    if (await copyText(id)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    }
  }

  return (
    <span className="run-thread">
      <span className="mono">{id}</span>
      <button
        type="button"
        className="text-button"
        onClick={copy}
        aria-label="Copy thread id"
      >
        {copied ? "Copied" : "Copy"}
      </button>
    </span>
  );
}

function RunStarting() {
  return (
    <article className="run-card is-starting" aria-busy="true" aria-live="polite">
      <p className="eyebrow">
        <span className="live-dot" aria-hidden="true" /> Starting run
      </p>
      <h2>Opening the search…</h2>
      <p className="run-copy">
        Registering the brief with the scout. Progress will appear here as the
        first nodes finish.
      </p>
      <div className="scan-track" aria-hidden="true">
        <span className="scan-bar" />
      </div>
    </article>
  );
}

function RunRunning({ run }: { run: RunResult }) {
  const planTitles =
    run.search_plan?.titles?.filter(
      (title): title is string => typeof title === "string" && title.length > 0,
    ) ?? [];

  return (
    <article
      className="run-card is-running"
      aria-busy="true"
      aria-label="Scouting run in progress"
    >
      <header className="run-card-head">
        <div>
          <p className="eyebrow">
            <span className="live-dot" aria-hidden="true" /> Live run
          </p>
          <h2>Scouting the market…</h2>
        </div>
        <RunThread id={run.thread_id} />
      </header>
      <p className="run-sub">
        {run.role}
        <span aria-hidden="true"> · </span>
        {run.location}
      </p>

      <div
        className="run-metrics"
        role="status"
        aria-live="polite"
        aria-label="Run counters"
      >
        <span>
          <strong>{run.postings_found}</strong> postings so far
        </span>
        <span>
          target <strong>{run.min_postings}</strong>
        </span>
        <span>
          <strong>{run.retry_count}</strong>{" "}
          {plural(run.retry_count, "retry", "retries")}
        </span>
      </div>

      {planTitles.length > 0 && (
        <div className="plan-row">
          <span className="eyebrow">Searching</span>
          <ul className="plan-titles">
            {planTitles.map((title) => (
              <li key={title}>{title}</li>
            ))}
          </ul>
        </div>
      )}

      <Timeline events={run.events} />

      <p className="run-note">
        This can take a minute. The page is polling the run; nothing is lost if
        you leave it open.
      </p>
      <div className="scan-track scan-track-thin" aria-hidden="true">
        <span className="scan-bar" />
      </div>
    </article>
  );
}

function RunPaused({ run }: { run: RunResult }) {
  const actions = useRunActions();
  return (
    <article className="run-card is-paused" aria-label="Run paused for answers">
      <header className="run-card-head">
        <div>
          <p className="eyebrow">Paused</p>
          <h2>I need a little more before I search.</h2>
        </div>
        <RunThread id={run.thread_id} />
      </header>
      <p className="run-sub">
        {run.role}
        <span aria-hidden="true"> · </span>
        {run.location}
      </p>

      <Timeline events={run.events} compact />

      <p className="run-note">
        Answer in the chat below. The run continues with your answers attached.
      </p>
      <button
        type="button"
        className="text-button"
        onClick={actions.onNew}
      >
        Start over
      </button>
    </article>
  );
}

function RunFailed({ run }: { run: RunResult }) {
  const actions = useRunActions();
  return (
    <article className="run-card is-failed" role="alert">
      <p className="eyebrow">Run failed</p>
      <h2>The search stopped before a brief was ready.</h2>
      <p className="run-copy">{run.error ?? "The run failed without an error message."}</p>
      <div className="failed-meta">
        <span className="eyebrow">Thread id</span>
        {run.thread_id ? <RunThread id={run.thread_id} /> : <span>Not created</span>}
      </div>
      {run.events.length > 0 && <Timeline events={run.events} compact />}
      <p className="run-note">
        The brief and any partial results remain attached to this thread in the
        run log. Adjust the intake and start again.
      </p>
      <button type="button" className="button button-primary" onClick={actions.onNew}>
        New run
      </button>
    </article>
  );
}

export function RunCard({ data }: { data: RunResult | null }) {
  const actions = useRunActions();
  if (!data) return <RunStarting />;

  switch (data.status) {
    case "running":
      return <RunRunning run={data} />;
    case "awaiting_answers":
      return <RunPaused run={data} />;
    case "completed":
      return <BriefView run={data} onNew={actions.onNew} />;
    case "failed":
      return <RunFailed run={data} />;
    default:
      return (
        <article className="run-card is-failed">
          <p className="eyebrow">Unknown state</p>
          <h2>This run returned an unfamiliar status.</h2>
          <p className="run-copy">
            {statusLabel(data.status)} · {data.thread_id}
          </p>
          <button
            type="button"
            className="button button-primary"
            onClick={actions.onNew}
          >
            New run
          </button>
        </article>
      );
  }
}
