import type {
  CreatedRun,
  Health,
  RunResult,
  RunSummary,
  StartRequest,
} from "./types";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function detailFromBody(body: unknown): string | null {
  if (!body || typeof body !== "object" || !("detail" in body)) return null;
  const detail = (body as { detail: unknown }).detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (!item || typeof item !== "object") return null;
        const record = item as { msg?: unknown; loc?: unknown };
        const message = typeof record.msg === "string" ? record.msg : null;
        if (!message) return null;
        const loc = Array.isArray(record.loc)
          ? record.loc.filter((part) => part !== "body").join(".")
          : "";
        return loc ? `${loc}: ${message}` : message;
      })
      .filter((item): item is string => Boolean(item));
    if (messages.length > 0) return messages.join("; ");
  }
  return null;
}

async function readJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiError(
      0,
      "The browser could not reach the server. Check that it is still running.",
    );
  }
  if (!response.ok) {
    const body = await readJson(response);
    const detail =
      detailFromBody(body) ??
      (typeof body === "string" && body.trim()
        ? body.trim()
        : `The server returned ${response.status}.`);
    throw new ApiError(response.status, detail);
  }
  return (await readJson(response)) as T;
}

export const api = {
  health(): Promise<Health> {
    return requestJson<Health>("/api/health");
  },

  listRuns(): Promise<RunSummary[]> {
    return requestJson<RunSummary[]>("/api/runs");
  },

  startRun(request: StartRequest): Promise<CreatedRun> {
    return requestJson<CreatedRun>("/api/runs", {
      method: "POST",
      body: JSON.stringify(request),
    });
  },

  getRun(threadId: string): Promise<RunResult> {
    return requestJson<RunResult>(
      `/api/runs/${encodeURIComponent(threadId)}`,
    );
  },

  submitAnswers(
    threadId: string,
    answers: Record<string, string>,
  ): Promise<CreatedRun> {
    return requestJson<CreatedRun>(
      `/api/runs/${encodeURIComponent(threadId)}/answers`,
      {
        method: "POST",
        body: JSON.stringify({ answers }),
      },
    );
  },

  async briefMarkdown(threadId: string): Promise<string> {
    const response = await fetch(
      `/api/runs/${encodeURIComponent(threadId)}/brief.md`,
    );
    if (!response.ok) {
      throw new ApiError(response.status, "The Markdown brief is not available.");
    }
    return response.text();
  },
};

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    return error.status === 0
      ? error.message
      : `Request failed (${error.status}): ${error.message}`;
  }
  if (error instanceof Error) return error.message;
  return "Something went wrong.";
}
