import { useState } from "react";
import type { Health, RunResult } from "../types";
import type { FormState } from "../lib/format";
import { EXAMPLES, statusLabel } from "../lib/format";
import { copyText } from "../lib/clipboard";

interface IntakePanelProps {
  form: FormState;
  formError: string | null;
  health: Health | null;
  run: RunResult | null;
  starting: boolean;
  active: boolean;
  onPatch: (patch: Partial<FormState>) => void;
  onExample: (role: string, location: string, details: string) => void;
  onSubmit: () => void;
  onNew: () => void;
}

function ThreadId({ id }: { id: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    const ok = await copyText(id);
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    }
  }

  return (
    <div className="thread-line">
      <span className="thread-label">Thread</span>
      <code>{id}</code>
      <button
        type="button"
        className="text-button"
        onClick={copy}
        aria-label="Copy thread id"
      >
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

export function IntakePanel({
  form,
  formError,
  health,
  run,
  starting,
  active,
  onPatch,
  onExample,
  onSubmit,
  onNew,
}: IntakePanelProps) {
  const terminal = run?.status === "completed" || run?.status === "failed";
  const showExamples = !run && !starting;

  return (
    <aside className="intake" id="intake" aria-label="Hiring brief">
      <div className="intake-head">
        <p className="eyebrow">Intake</p>
        <h1>Brief the scout.</h1>
        <p className="intake-lede">
          One role, one market. The scout searches real postings, pauses when a
          decision is needed, and returns a sourced brief.
        </p>
      </div>

      <form
        className="intake-form"
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit();
        }}
      >
        <div className="field">
          <label htmlFor="intake-role">
            Role <span className="required" aria-hidden="true">*</span>
          </label>
          <input
            id="intake-role"
            name="role"
            value={form.role}
            onChange={(event) => onPatch({ role: event.target.value })}
            placeholder="Staff Platform Engineer"
            autoComplete="off"
            required
          />
        </div>

        <div className="field">
          <label htmlFor="intake-location">
            Location <span className="required" aria-hidden="true">*</span>
          </label>
          <input
            id="intake-location"
            name="location"
            value={form.location}
            onChange={(event) => onPatch({ location: event.target.value })}
            placeholder="Berlin, Germany"
            autoComplete="off"
            required
          />
        </div>

        <div className="field">
          <label htmlFor="intake-details">Context</label>
          <textarea
            id="intake-details"
            name="details"
            value={form.details}
            onChange={(event) => onPatch({ details: event.target.value })}
            placeholder="What changes this search? Seniority, must-have skills, remote policy, a salary constraint…"
            rows={4}
          />
        </div>

        <details className="advanced">
          <summary>Search guardrails</summary>
          <div className="advanced-grid">
            <div className="field">
              <label htmlFor="intake-min-postings">Minimum postings</label>
              <input
                id="intake-min-postings"
                name="minPostings"
                type="number"
                min={1}
                max={500}
                inputMode="numeric"
                value={form.minPostings}
                onChange={(event) =>
                  onPatch({ minPostings: event.target.value })
                }
                placeholder={
                  health ? String(health.min_postings) : "Server default"
                }
              />
            </div>
            <div className="field">
              <label htmlFor="intake-tool-cap">Tool-call cap</label>
              <input
                id="intake-tool-cap"
                name="maxToolCalls"
                type="number"
                min={1}
                max={50}
                inputMode="numeric"
                value={form.maxToolCalls}
                onChange={(event) =>
                  onPatch({ maxToolCalls: event.target.value })
                }
                placeholder={
                  health ? String(health.tool_call_cap) : "Server default"
                }
              />
            </div>
          </div>
          <p className="field-note">
            The scout broadens a thin search up to the cap. Leave either blank
            to use the server default.
          </p>
        </details>

        {formError && (
          <p className="form-error" role="alert">
            {formError}
          </p>
        )}

        <div className="intake-actions">
          <button
            type="submit"
            className="button button-primary"
            disabled={starting || active}
          >
            {starting
              ? "Starting…"
              : active
                ? "Run in progress"
                : terminal
                  ? "Start another run"
                  : "Start scouting"}
            {!starting && !active && (
              <span aria-hidden="true" className="button-arrow">→</span>
            )}
          </button>
          {(terminal || run) && (
            <button
              type="button"
              className="button button-quiet"
              onClick={onNew}
            >
              New run
            </button>
          )}
        </div>
      </form>

      {showExamples && (
        <div className="examples">
          <p className="eyebrow">Starting points</p>
          <div className="example-list">
            {EXAMPLES.map((example) => (
              <button
                key={example.label}
                type="button"
                className="example"
                onClick={() =>
                  onExample(example.role, example.location, example.details)
                }
              >
                {example.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {run && (
        <section className="current-run" aria-label="Current run">
          <div className="current-run-head">
            <span className="eyebrow">Current run</span>
            <span className={`status-chip status-${run.status}`}>
              {statusLabel(run.status)}
            </span>
          </div>
          <p className="current-run-title">
            {run.role}
            <span aria-hidden="true"> · </span>
            {run.location}
          </p>
          <ThreadId id={run.thread_id} />
          <dl className="mini-facts">
            <div>
              <dt>Postings</dt>
              <dd>{run.postings_found}</dd>
            </div>
            <div>
              <dt>Retries</dt>
              <dd>{run.retry_count}</dd>
            </div>
            <div>
              <dt>Min. target</dt>
              <dd>{run.min_postings}</dd>
            </div>
          </dl>
          {run.status === "awaiting_answers" && (
            <p className="current-run-note">
              Answer the questions in the conversation to continue the same
              run.
            </p>
          )}
          {run.status === "running" && (
            <p className="current-run-note">
              This run is live. Progress appears in the conversation as nodes
              finish.
            </p>
          )}
        </section>
      )}

      <p className="intake-foot">
        Evidence is drawn from live postings and public pages. Treat the brief
        as a starting point, not a verdict.
      </p>
    </aside>
  );
}
