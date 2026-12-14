import type { RunEvent } from "../types";
import { eventDetail, kindLabel } from "../lib/format";

export function Timeline({
  events,
  compact = false,
}: {
  events: RunEvent[];
  compact?: boolean;
}) {
  if (events.length === 0) {
    return (
      <p className="timeline-empty">
        The run is opening the intake and checking the request…
      </p>
    );
  }

  return (
    <ol
      className={`timeline${compact ? " timeline-compact" : ""}`}
      aria-label="Run progress"
    >
      {events.map((event) => {
        const detail = eventDetail(event);
        return (
          <li key={event.seq} className={`timeline-item is-${event.kind}`}>
            <span className="timeline-rail" aria-hidden="true">
              <span className="timeline-dot" />
            </span>
            <div className="timeline-body">
              <div className="timeline-heading">
                <span className="timeline-kind">{kindLabel(event.kind)}</span>
                <span className="timeline-label">{event.label}</span>
              </div>
              {detail && <p className="timeline-detail">{detail}</p>}
            </div>
            <span className="timeline-seq" aria-hidden="true">
              {String(event.seq).padStart(2, "0")}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
