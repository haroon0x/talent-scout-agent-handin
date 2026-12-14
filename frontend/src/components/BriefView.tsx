import { useState } from "react";
import type { RunResult } from "../types";
import {
  confidenceClass,
  formatSalaryFromAnalysis,
  outlookClass,
  plural,
  sourceLabel,
} from "../lib/format";
import { copyText } from "../lib/clipboard";
import { api } from "../api";

function CopyButton({
  label,
  getText,
}: {
  label: string;
  getText: () => Promise<string> | string;
}) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");

  async function handleCopy() {
    try {
      const text = await getText();
      const ok = await copyText(text);
      setState(ok ? "copied" : "failed");
    } catch {
      setState("failed");
    }
    window.setTimeout(() => setState("idle"), 1800);
  }

  return (
    <button type="button" className="button button-small button-quiet" onClick={handleCopy}>
      {state === "copied"
        ? "Copied"
        : state === "failed"
          ? "Copy failed"
          : label}
    </button>
  );
}

function sourceHref(source: string): string | null {
  try {
    const parsed = new URL(source);
    return parsed.protocol === "http:" || parsed.protocol === "https:"
      ? parsed.toString()
      : null;
  } catch {
    return null;
  }
}

export function BriefView({
  run,
  onNew,
}: {
  run: RunResult;
  onNew: () => void;
}) {
  const brief = run.brief;
  if (!brief) {
    return (
      <article className="run-card is-failed">
        <p className="eyebrow">Run finished</p>
        <h2>The run completed without a brief.</h2>
        <p className="run-copy">
          {run.error ??
            "The search stopped before the model produced a brief. The progress log may show where it ended."}
        </p>
        <p className="mono run-thread">{run.thread_id}</p>
        <button type="button" className="button button-primary" onClick={onNew}>
          New run
        </button>
      </article>
    );
  }

  const notes = brief.run_notes ?? {
    questions_asked: [],
    answers_given: [],
    postings_analysed: 0,
    assumptions: [],
    retries: 0,
  };
  const insights = Array.isArray(brief.insights) ? brief.insights : [];
  const recommendations = brief.recommendations;
  const context = Array.isArray(brief.market_context)
    ? brief.market_context
    : [];
  const assumptions =
    notes.assumptions && notes.assumptions.length > 0
      ? notes.assumptions
      : run.assumptions;
  const postingsAnalysed =
    notes.postings_analysed || run.postings_found || 0;
  const salary = formatSalaryFromAnalysis(run);
  const employers =
    typeof run.analysis?.distinct_employers === "number"
      ? run.analysis.distinct_employers
      : null;
  const notesJson = JSON.stringify(brief, null, 2);
  const jsonHref = `/api/runs/${encodeURIComponent(run.thread_id)}/brief.json`;
  const markdownHref = `/api/runs/${encodeURIComponent(run.thread_id)}/brief.md`;

  return (
    <article className="brief" aria-labelledby="brief-title">
      <header className="brief-head">
        <div className="brief-kicker">
          <p className="eyebrow">Market brief</p>
          <span className="status-chip status-completed">Grounded</span>
        </div>
        <h2 id="brief-title">
          {run.role}
          <span className="brief-sep" aria-hidden="true">/</span>
          {run.location}
        </h2>
        <div className="brief-meta">
          <span className="mono">{run.thread_id}</span>
          <span aria-hidden="true">·</span>
          <span>
            {postingsAnalysed} {plural(postingsAnalysed, "posting")} analysed
          </span>
          {run.retry_count > 0 && (
            <>
              <span aria-hidden="true">·</span>
              <span>{run.retry_count} {plural(run.retry_count, "retry", "retries")}</span>
            </>
          )}
        </div>
      </header>

      <p className="brief-summary">{brief.summary}</p>

      <div className="brief-stats" aria-label="Evidence at a glance">
        <div className="brief-stat">
          <span className="stat-value">{postingsAnalysed}</span>
          <span className="stat-label">Postings analysed</span>
        </div>
        <div className="brief-stat">
          <span className="stat-value">{employers ?? "—"}</span>
          <span className="stat-label">Distinct employers</span>
        </div>
        <div className="brief-stat">
          <span className="stat-value">{salary ?? "—"}</span>
          <span className="stat-label">Median advertised</span>
        </div>
        <div className="brief-stat">
          <span className="stat-value">{insights.length}</span>
          <span className="stat-label">Evidence-backed insights</span>
        </div>
      </div>

      <section className={`outlook-band ${outlookClass(brief.hiring_outlook)}`}>
        <div className="outlook-heading">
          <p className="eyebrow">Hiring outlook</p>
          <p className="outlook-value">{brief.hiring_outlook}</p>
        </div>
        <p className="outlook-reason">{brief.outlook_reason}</p>
      </section>

      <section className="brief-section" aria-labelledby="insights-title">
        <div className="section-head">
          <h3 id="insights-title">What the postings say</h3>
          <p className="section-note">
            Confidence is the model's judgement; each card shows how many
            postings backed it.
          </p>
        </div>
        {insights.length > 0 ? (
          <div className="insight-grid">
            {insights.map((insight, index) => (
              <article className="insight-card" key={`${insight.text}-${index}`}>
                <div className="insight-top">
                  <span className={`confidence ${confidenceClass(insight.confidence)}`}>
                    {insight.confidence} confidence
                  </span>
                  <span className="evidence-count">
                    {insight.evidence_count}{" "}
                    {plural(insight.evidence_count, "posting")}
                  </span>
                </div>
                <p>{insight.text}</p>
              </article>
            ))}
          </div>
        ) : (
          <p className="empty-note">No insight cards were recorded.</p>
        )}
      </section>

      {recommendations && (
        <section className="brief-section" aria-labelledby="recommendations-title">
          <div className="section-head">
            <h3 id="recommendations-title">Recommendations</h3>
          </div>
          <div className="recommendation-grid">
            <div className="recommendation">
              <p className="eyebrow">Suggested title</p>
              <p className="recommendation-value">
                {recommendations.suggested_title || "—"}
              </p>
            </div>
            <div className="recommendation">
              <p className="eyebrow">Salary band</p>
              <p className="recommendation-value">
                {recommendations.salary_band || "Not enough disclosed data"}
              </p>
            </div>
            <div className="recommendation recommendation-wide">
              <p className="eyebrow">Skills to lead with</p>
              {recommendations.top_skills.length > 0 ? (
                <ul className="skill-list">
                  {recommendations.top_skills.map((skill) => (
                    <li key={skill}>{skill}</li>
                  ))}
                </ul>
              ) : (
                <p className="recommendation-value">—</p>
              )}
            </div>
          </div>
        </section>
      )}

      {context.length > 0 && (
        <section className="brief-section" aria-labelledby="context-title">
          <div className="section-head">
            <h3 id="context-title">Market context</h3>
            <p className="section-note">
              Non-posting findings, with the pages behind them.
            </p>
          </div>
          <ol className="context-list">
            {context.map((item, index) => (
              <li key={`${item.text}-${index}`}>
                <span className="context-number" aria-hidden="true">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <div>
                  <p>{item.text}</p>
                  {item.sources.length > 0 && (
                    <div className="source-row">
                      {item.sources.map((source) => {
                        const href = sourceHref(source);
                        return href ? (
                          <a
                            key={source}
                            className="source-link"
                            href={href}
                            target="_blank"
                            rel="noreferrer"
                          >
                            {sourceLabel(href)}
                            <span aria-hidden="true">↗</span>
                          </a>
                        ) : (
                          <span key={source} className="source-plain">
                            {source}
                          </span>
                        );
                      })}
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ol>
        </section>
      )}

      <section className="brief-section run-notes" aria-labelledby="notes-title">
        <div className="section-head">
          <h3 id="notes-title">Run notes</h3>
          <p className="section-note">
            What the scout was told, and what it had to assume.
          </p>
        </div>

        <div className="notes-grid">
          <div className="notes-block">
            <h4>Questions asked</h4>
            {notes.questions_asked.length > 0 ? (
              <ul className="plain-list">
                {notes.questions_asked.map((question) => (
                  <li key={question}>{question}</li>
                ))}
              </ul>
            ) : (
              <p className="empty-note">The request was clear enough to proceed.</p>
            )}
          </div>
          <div className="notes-block">
            <h4>Answers given</h4>
            {notes.answers_given.length > 0 ? (
              <ul className="plain-list mono-list">
                {notes.answers_given.map((answer) => (
                  <li key={answer}>{answer}</li>
                ))}
              </ul>
            ) : (
              <p className="empty-note">No clarifying answers were needed.</p>
            )}
          </div>
        </div>

        <div className="notes-block">
          <h4>Assumptions</h4>
          {assumptions.length > 0 ? (
            <ul className="plain-list">
              {assumptions.slice(0, 8).map((assumption) => (
                <li key={assumption}>{assumption}</li>
              ))}
            </ul>
          ) : (
            <p className="empty-note">No assumptions were recorded.</p>
          )}
          {assumptions.length > 8 && (
            <p className="empty-note">
              {assumptions.length - 8} more in the downloaded brief.
            </p>
          )}
        </div>

        {run.tool_errors.length > 0 && (
          <div className="notes-block notes-warning">
            <h4>Tool notes</h4>
            <ul className="plain-list">
              {run.tool_errors.map((error) => (
                <li key={error}>{error}</li>
              ))}
            </ul>
          </div>
        )}

        <div className="notes-block">
          <h4>How this brief was made</h4>
          <dl className="notes-facts">
            <div>
              <dt>Postings found</dt>
              <dd>{run.postings_found}</dd>
            </div>
            <div>
              <dt>Postings analysed</dt>
              <dd>{postingsAnalysed}</dd>
            </div>
            <div>
              <dt>Retries</dt>
              <dd>{run.retry_count}</dd>
            </div>
            <div>
              <dt>Median</dt>
              <dd>{salary ?? "Not disclosed"}</dd>
            </div>
            {typeof run.analysis?.relevant_postings === "number" && (
              <div>
                <dt>Relevant</dt>
                <dd>{run.analysis.relevant_postings}</dd>
              </div>
            )}
            {run.search_plan?.titles && run.search_plan.titles.length > 0 && (
              <div className="notes-facts-wide">
                <dt>Titles searched</dt>
                <dd>{run.search_plan.titles.join(" · ")}</dd>
              </div>
            )}
          </dl>
        </div>
      </section>

      <footer className="brief-actions">
        <div className="brief-actions-main">
          <a className="button button-small" href={jsonHref} download>
            Download JSON
          </a>
          <a className="button button-small" href={markdownHref} download>
            Download Markdown
          </a>
          <CopyButton label="Copy JSON" getText={() => notesJson} />
          <CopyButton
            label="Copy Markdown"
            getText={() => api.briefMarkdown(run.thread_id)}
          />
        </div>
        <button type="button" className="button button-small button-quiet" onClick={onNew}>
          New run
        </button>
      </footer>

      <p className="brief-disclaimer">
        Built from postings and public pages retrieved at run time. Salary
        figures are advertised ranges, not offers.
      </p>
    </article>
  );
}
