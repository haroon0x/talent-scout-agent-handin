import type {
  EventKind,
  RunEvent,
  RunResult,
  RunStatus,
  StartRequest,
} from "../types";

export interface FormState {
  role: string;
  location: string;
  details: string;
  minPostings: string;
  maxToolCalls: string;
}

export const EMPTY_FORM: FormState = {
  role: "",
  location: "",
  details: "",
  minPostings: "",
  maxToolCalls: "",
};

export type BuildResult =
  | { ok: true; request: StartRequest }
  | { ok: false; error: string; field: keyof FormState | null };

function positiveInteger(
  value: string,
  label: string,
  max: number,
): { ok: true; value: number | undefined } | { ok: false; error: string } {
  const text = value.trim();
  if (!text) return { ok: true, value: undefined };
  if (!/^\d+$/.test(text)) {
    return { ok: false, error: `${label} must be a whole number.` };
  }
  const parsed = Number.parseInt(text, 10);
  if (parsed < 1 || parsed > max) {
    return { ok: false, error: `${label} must be between 1 and ${max}.` };
  }
  return { ok: true, value: parsed };
}

export function buildRequest(form: FormState): BuildResult {
  const role = form.role.trim();
  const location = form.location.trim();
  if (!role) {
    return {
      ok: false,
      error: "Add the role you are hiring for.",
      field: "role",
    };
  }
  if (!location) {
    return {
      ok: false,
      error: "Add a location or market for the search.",
      field: "location",
    };
  }
  const minPostings = positiveInteger(
    form.minPostings,
    "Minimum postings",
    500,
  );
  if (!minPostings.ok) {
    return { ok: false, error: minPostings.error, field: "minPostings" };
  }
  const maxToolCalls = positiveInteger(
    form.maxToolCalls,
    "Tool-call cap",
    50,
  );
  if (!maxToolCalls.ok) {
    return { ok: false, error: maxToolCalls.error, field: "maxToolCalls" };
  }
  return {
    ok: true,
    request: {
      role,
      location,
      details: form.details.trim(),
      ...(minPostings.value !== undefined
        ? { min_postings: minPostings.value }
        : {}),
      ...(maxToolCalls.value !== undefined
        ? { max_tool_calls: maxToolCalls.value }
        : {}),
    },
  };
}

const LEAD_IN =
  /^(?:please\s+)?(?:find|hire|hiring|looking\s+for|i\s+need|i'm\s+hiring|we're\s+hiring)\s+(?:me\s+)?(?:a|an|for)?\s*/i;

export interface ParsedComposerRequest {
  request: StartRequest;
  role: string;
  location: string;
  details: string;
}

/**
 * Turn the composer's prose into a request when the intake fields are empty.
 * Accepts "Role in Location — extra notes"; anything else falls back to the
 * location field when only a role is missing.
 */
export function parseComposerRequest(
  rawText: string,
  form: FormState,
): ParsedComposerRequest | null {
  const text = rawText.trim();
  if (!text) return null;

  const role = form.role.trim();
  const location = form.location.trim();
  if (role && location) {
    const details = [form.details.trim(), text].filter(Boolean).join("\n\n");
    const built = buildRequest(form);
    const limits = built.ok
      ? {
          ...(built.request.min_postings !== undefined
            ? { min_postings: built.request.min_postings }
            : {}),
          ...(built.request.max_tool_calls !== undefined
            ? { max_tool_calls: built.request.max_tool_calls }
            : {}),
        }
      : {};
    return {
      request: { role, location, details, ...limits },
      role,
      location,
      details,
    };
  }

  const match = text.match(
    /^\s*(.+?)\s+(?:in|near)\s+([^—–\n,]+?)(?:\s*[—–-]\s*([\s\S]+))?\s*$/i,
  );
  if (match) {
    const parsedRole = match[1].replace(LEAD_IN, "").trim();
    const parsedLocation = match[2].trim();
    const extra = (match[3] ?? "").trim();
    if (parsedRole && parsedLocation) {
      const details = [form.details.trim(), extra].filter(Boolean).join("\n\n");
      return {
        request: { role: parsedRole, location: parsedLocation, details },
        role: parsedRole,
        location: parsedLocation,
        details,
      };
    }
  }

  if (location && !role) {
    const details = [form.details.trim(), text].filter(Boolean).join("\n\n");
    return {
      request: { role: text, location, details },
      role: text,
      location,
      details,
    };
  }

  return null;
}

export const EXAMPLES: Array<{
  label: string;
  role: string;
  location: string;
  details: string;
}> = [
  {
    label: "Platform engineer · Berlin",
    role: "Staff Platform Engineer",
    location: "Berlin, Germany",
    details:
      "Series B fintech, hybrid three days a week. Looking for Go, Kubernetes and platform ownership, not people management.",
  },
  {
    label: "Data analyst · Austin",
    role: "Senior Data Analyst",
    location: "Austin, TX",
    details:
      "Product analytics team. SQL and Python matter most; the role is remote-friendly within Texas.",
  },
  {
    label: "Product designer · Remote",
    role: "Product Designer",
    location: "Remote (Europe)",
    details:
      "Design systems and B2B SaaS. A portfolio-led search; salary can be benchmarked in EUR.",
  },
];

export function formatRequestText(request: StartRequest): string {
  return [request.role, request.location, request.details]
    .filter((part): part is string => Boolean(part && part.trim()))
    .join(" · ");
}

export function statusLabel(status: RunStatus): string {
  switch (status) {
    case "running":
      return "Scouting";
    case "awaiting_answers":
      return "Needs your input";
    case "completed":
      return "Brief ready";
    case "failed":
      return "Run failed";
  }
}

const KIND_LABEL: Record<EventKind, string> = {
  node: "Step",
  interrupt: "Pause",
  done: "Done",
  error: "Error",
};

export function kindLabel(kind: EventKind): string {
  return KIND_LABEL[kind];
}

function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function formatMoney(
  value: number | null | undefined,
  currency: string | null | undefined,
): string | null {
  if (value === null || value === undefined) return null;
  const code = (currency || "USD").toUpperCase();
  try {
    return new Intl.NumberFormat("en", {
      style: "currency",
      currency: code,
      maximumFractionDigits: 0,
    }).format(value);
  } catch {
    return `${code} ${Math.round(value).toLocaleString("en")}`;
  }
}

export function formatSalaryFromAnalysis(run: RunResult): string | null {
  const salary = run.analysis.salary;
  if (!salary) return null;
  const median = asNumber(salary.median);
  if (median === null) return null;
  const money = formatMoney(median, salary.currency);
  if (!money) return null;
  const period =
    typeof salary.period === "string" && salary.period
      ? ` / ${salary.period}`
      : "";
  return `${money}${period}`;
}

export function eventDetail(event: RunEvent): string | null {
  const detail = event.detail ?? {};
  switch (event.node) {
    case "assess_clarity":
      return detail.needs_clarification === true
        ? "The request needs a decision before searching."
        : "The request is clear enough to search.";
    case "plan": {
      const titles = Array.isArray(detail.titles)
        ? detail.titles.filter((item): item is string => typeof item === "string")
        : [];
      const location =
        typeof detail.location === "string" ? detail.location : "";
      const days = asNumber(detail.date_range_days);
      const parts = [
        titles.length > 0 ? titles.join(" · ") : null,
        location || null,
        days !== null ? `last ${days} days` : null,
      ];
      return parts.filter((part): part is string => Boolean(part)).join(" — ") || null;
    }
    case "fetch": {
      const postings = asNumber(detail.postings);
      const sources = Array.isArray(detail.sources) ? detail.sources : [];
      const sourceText = sources
        .map((item) => {
          if (!item || typeof item !== "object") return null;
          const record = item as { source?: unknown; kept?: unknown };
          const source =
            typeof record.source === "string" ? record.source : "source";
          const kept = asNumber(record.kept);
          return kept !== null ? `${source} ${kept}` : source;
        })
        .filter((item): item is string => Boolean(item))
        .join(" · ");
      const pieces = [
        postings !== null ? `${postings} postings kept` : null,
        sourceText || null,
      ];
      return pieces.filter((piece): piece is string => Boolean(piece)).join(" — ") || null;
    }
    case "broaden": {
      const retry = asNumber(detail.retry_count);
      return retry !== null ? `Retry ${retry}` : null;
    }
    case "analyze": {
      const relevant = asNumber(detail.relevant_postings);
      const employers = asNumber(detail.distinct_employers);
      const median = asNumber(detail.median);
      const currency =
        typeof detail.currency === "string" ? detail.currency : null;
      const pieces = [
        relevant !== null ? `${relevant} relevant postings` : null,
        employers !== null ? `${employers} employers` : null,
        median !== null ? `median ${formatMoney(median, currency)}` : null,
      ];
      return pieces.filter((piece): piece is string => Boolean(piece)).join(" · ") || null;
    }
    case "research": {
      const pages = asNumber(detail.pages);
      return pages !== null ? `${pages} external pages read` : null;
    }
    case "brief": {
      const outlook =
        typeof detail.outlook === "string" ? detail.outlook : null;
      const insights = asNumber(detail.insights);
      const pieces = [
        outlook ? `Outlook: ${outlook}` : null,
        insights !== null ? `${insights} insights` : null,
      ];
      return pieces.filter((piece): piece is string => Boolean(piece)).join(" · ") || null;
    }
    default:
      return null;
  }
}

export function sourceLabel(url: string): string {
  try {
    const parsed = new URL(url);
    return parsed.hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

export function confidenceClass(confidence: string): string {
  switch (confidence) {
    case "High":
      return "confidence-high";
    case "Medium":
      return "confidence-medium";
    case "Low":
      return "confidence-low";
    default:
      return "confidence-medium";
  }
}

export function outlookClass(outlook: string): string {
  switch (outlook) {
    case "Favourable":
      return "outlook-favourable";
    case "Hard to fill":
      return "outlook-hard";
    case "Competitive":
      return "outlook-competitive";
    default:
      return "outlook-competitive";
  }
}

export function plural(count: number, singular: string, pluralForm?: string): string {
  return count === 1 ? singular : (pluralForm ?? `${singular}s`);
}
