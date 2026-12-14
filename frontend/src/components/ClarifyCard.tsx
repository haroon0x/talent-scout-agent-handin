import { useState } from "react";

interface ClarifyCardProps {
  questions: string[];
  submitting: boolean;
  error: string | null;
  onSubmit: (answers: Record<string, string>) => void;
}

export function ClarifyCard({
  questions,
  submitting,
  error,
  onSubmit,
}: ClarifyCardProps) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const answered = questions.filter(
    (question) => (answers[question] ?? "").trim().length > 0,
  ).length;

  return (
    <div className="clarify" role="group" aria-labelledby="clarify-title">
      <div className="clarify-head">
        <span className="clarify-mark" aria-hidden="true">?</span>
        <div>
          <p className="eyebrow">Paused for a decision</p>
          <h3 id="clarify-title">
            A little more context would sharpen the search.
          </h3>
        </div>
      </div>
      <p className="clarify-lede">
        The request was ambiguous in a way the model should not guess at.
        Answer any that apply; the run continues with your answers attached.
      </p>

      <form
        className="clarify-form"
        onSubmit={(event) => {
          event.preventDefault();
          const cleaned = Object.fromEntries(
            Object.entries(answers)
              .map(([question, answer]) => [question, answer.trim()] as const)
              .filter(([, answer]) => answer.length > 0),
          );
          if (Object.keys(cleaned).length > 0) onSubmit(cleaned);
        }}
      >
        {questions.map((question, index) => {
          const id = `clarify-${index}`;
          return (
            <div className="clarify-field" key={question}>
              <label htmlFor={id}>
                <span className="clarify-number" aria-hidden="true">
                  {String(index + 1).padStart(2, "0")}
                </span>
                {question}
              </label>
              <input
                id={id}
                type="text"
                value={answers[question] ?? ""}
                onChange={(event) =>
                  setAnswers((previous) => ({
                    ...previous,
                    [question]: event.target.value,
                  }))
                }
                placeholder="Your answer"
                autoComplete="off"
              />
            </div>
          );
        })}

        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}

        <div className="clarify-actions">
          <p className="clarify-count" aria-live="polite">
            {answered} of {questions.length} answered
          </p>
          <button
            type="submit"
            className="button button-primary"
            disabled={answered === 0 || submitting}
          >
            {submitting ? "Sending…" : "Send answers"}
            {!submitting && <span aria-hidden="true" className="button-arrow">→</span>}
          </button>
        </div>
      </form>
    </div>
  );
}
