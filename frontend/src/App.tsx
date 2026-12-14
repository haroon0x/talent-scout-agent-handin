import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  type AppendMessage,
  type MessageStatus,
  type ThreadMessageLike,
} from "@assistant-ui/react";
import { api, describeError } from "./api";
import type {
  Health,
  RunResult,
  RunStatus,
  RunSummary,
  StartRequest,
} from "./types";
import { EMPTY_FORM, parseComposerRequest } from "./lib/format";
import { uid } from "./lib/ids";
import { TopBar } from "./components/TopBar";
import { ChatThread } from "./components/ChatThread";
import { Sidebar } from "./components/Sidebar";
import { RunActionsProvider, type RunActions } from "./components/RunCard";

type StoreMessage =
  | {
      id: string;
      role: "user";
      createdAt: Date;
      kind: "request";
      request: StartRequest;
    }
  | {
      id: string;
      role: "user";
      createdAt: Date;
      kind: "text";
      text: string;
    }
  | {
      id: string;
      role: "assistant";
      createdAt: Date;
      kind: "text";
      text: string;
    }
  | {
      id: string;
      role: "assistant";
      createdAt: Date;
      kind: "run";
      run: RunResult | null;
    };

interface ClarifyState {
  threadId: string;
  questions: string[];
  index: number;
  answers: Record<string, string>;
}

function welcomeMessage(): StoreMessage {
  return {
    id: "welcome",
    role: "assistant",
    createdAt: new Date(),
    kind: "text",
    text:
      "I turn a hiring request into a grounded market picture: what employers actually post, what they ask for, what they pay, and where the evidence is thin.\n\n" +
      "Tell me the role, the market, and anything that changes the search: seniority, must-have skills, remote policy, salary constraints. Example: “Senior Data Analyst in Austin — SQL, Python, hybrid.” I will ask in chat if I need more.",
  };
}

function runMessageStatus(run: RunResult | null): MessageStatus {
  if (!run) return { type: "running" };
  switch (run.status) {
    case "running":
      return { type: "running" };
    case "awaiting_answers":
      return { type: "requires-action", reason: "interrupt" };
    case "completed":
      return { type: "complete", reason: "stop" };
    case "failed":
      return {
        type: "incomplete",
        reason: "error",
        error: run.error ?? "The run failed.",
      };
  }
}

function isTerminal(status: RunStatus): boolean {
  return status === "completed" || status === "failed";
}

function toThreadMessageLike(message: StoreMessage): ThreadMessageLike {
  if (message.role === "user") {
    return {
      id: message.id,
      role: "user",
      createdAt: message.createdAt,
      content:
        message.kind === "request"
          ? [{ type: "data-request", data: message.request }]
          : [{ type: "text", text: message.text }],
    };
  }
  if (message.kind === "text") {
    return {
      id: message.id,
      role: "assistant",
      createdAt: message.createdAt,
      content: [{ type: "text", text: message.text }],
      status: { type: "complete", reason: "stop" },
    };
  }
  return {
    id: message.id,
    role: "assistant",
    createdAt: message.createdAt,
    content: [{ type: "data-run", data: message.run }],
    status: runMessageStatus(message.run),
  };
}

function placeholderRun(
  request: StartRequest,
  threadId: string,
  health: Health | null,
): RunResult {
  return {
    thread_id: threadId,
    status: "running",
    role: request.role,
    location: request.location,
    details: request.details ?? "",
    min_postings: request.min_postings ?? health?.min_postings ?? 30,
    tool_call_cap: request.max_tool_calls ?? health?.tool_call_cap ?? 8,
    questions: [],
    questions_asked: [],
    answers: {},
    events: [],
    postings_found: 0,
    retry_count: 0,
    analysis: {},
    search_plan: {},
    source_reports: [],
    research_sources: [],
    assumptions: [],
    tool_errors: [],
    brief: null,
    brief_markdown: null,
    error: null,
  };
}

function failedRun(
  request: StartRequest,
  error: string,
  health: Health | null,
): RunResult {
  return {
    ...placeholderRun(request, "", health),
    status: "failed",
    error,
    events: [
      {
        seq: 1,
        node: "error",
        label: "The run failed",
        kind: "error",
        detail: { error },
      },
    ],
  };
}

function appendText(message: AppendMessage): string {
  return message.content
    .map((part) => (part.type === "text" ? part.text : ""))
    .join("\n")
    .trim();
}

export default function App() {
  const [messages, setMessages] = useState<StoreMessage[]>(() => [
    welcomeMessage(),
  ]);
  const [run, setRun] = useState<RunResult | null>(null);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [answering, setAnswering] = useState(false);
  const [answerError, setAnswerError] = useState<string | null>(null);
  const [pollKey, setPollKey] = useState(0);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [composerNotice, setComposerNotice] = useState<string | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState(false);
  const [clarify, setClarify] = useState<ClarifyState | null>(null);
  const [intakeDraft, setIntakeDraft] = useState<string | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [runsLoading, setRunsLoading] = useState(true);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);

  const assistantId = useRef<string | null>(null);
  const generation = useRef(0);
  const clarifiedThread = useRef<string | null>(null);
  const lastRunStatus = useRef<RunStatus | null>(null);

  const busy = starting || run?.status === "running";
  const paused = run?.status === "awaiting_answers";

  const refreshRuns = useCallback(async () => {
    try {
      const next = await api.listRuns();
      setRuns(next);
      setRunsError(null);
    } catch (error) {
      setRunsError(describeError(error));
    } finally {
      setRunsLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshRuns();
  }, [refreshRuns]);

  useEffect(() => {
    let cancelled = false;
    api
      .health()
      .then((value) => {
        if (!cancelled) setHealth(value);
      })
      .catch(() => {
        if (!cancelled) setHealthError(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const applyRun = useCallback((next: RunResult) => {
    const previousStatus = lastRunStatus.current;
    lastRunStatus.current = next.status;
    setRun(next);
    if (isTerminal(next.status) && previousStatus !== next.status) {
      void refreshRuns();
    }
    const id = assistantId.current;
    if (!id) return;
    setMessages((previous) =>
      previous.map((message) =>
        message.id === id &&
        message.role === "assistant" &&
        message.kind === "run"
          ? { ...message, run: next }
          : message,
      ),
    );
  }, [refreshRuns]);

  useEffect(() => {
    if (!threadId) return;
    let cancelled = false;
    let timer: number | undefined;
    let failures = 0;

    const schedule = (delay: number) => {
      timer = window.setTimeout(() => {
        void tick();
      }, delay);
    };

    const tick = async () => {
      try {
        const next = await api.getRun(threadId);
        if (cancelled) return;
        failures = 0;
        setConnectionError(null);
        applyRun(next);
        if (next.status === "running") schedule(1000);
      } catch (error) {
        if (cancelled) return;
        failures += 1;
        setConnectionError(describeError(error));
        if (failures < 4) schedule(1800);
      }
    };

    schedule(350);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [threadId, pollKey, applyRun]);

  useEffect(() => {
    if (
      !run ||
      run.status !== "awaiting_answers" ||
      run.questions.length === 0
    ) {
      return;
    }
    if (clarifiedThread.current === run.thread_id) return;
    clarifiedThread.current = run.thread_id;
    const questions = [...run.questions];
    setClarify({
      threadId: run.thread_id,
      questions,
      index: 0,
      answers: {},
    });
    setMessages((previous) => [
      ...previous,
      {
        id: uid(),
        role: "assistant",
        createdAt: new Date(),
        kind: "text",
        text:
          questions.length === 1
            ? "Before I search, I need one thing."
            : `Before I search, I need ${questions.length} things.`,
      },
      {
        id: uid(),
        role: "assistant",
        createdAt: new Date(),
        kind: "text",
        text: questions[0],
      },
    ]);
  }, [run]);

  const startRun = useCallback(
    async (request: StartRequest) => {
      const currentGeneration = generation.current + 1;
      generation.current = currentGeneration;
      setStarting(true);
      setAnswerError(null);
      setComposerNotice(null);
      setConnectionError(null);
      setClarify(null);
      clarifiedThread.current = null;
      setIntakeDraft(null);
      setRun(null);
      setThreadId(null);
      lastRunStatus.current = null;
      setSidebarOpen(false);

      const assistant = uid();
      assistantId.current = assistant;
      setMessages([
        {
          id: uid(),
          role: "user",
          createdAt: new Date(),
          kind: "request",
          request,
        },
        {
          id: assistant,
          role: "assistant",
          createdAt: new Date(),
          kind: "run",
          run: null,
        },
      ]);

      try {
        const created = await api.startRun(request);
        if (generation.current !== currentGeneration) return;
        const snapshot = placeholderRun(request, created.thread_id, health);
        setThreadId(created.thread_id);
        applyRun(snapshot);
        setPollKey((key) => key + 1);
        void refreshRuns();
      } catch (error) {
        if (generation.current !== currentGeneration) return;
        const message = describeError(error);
        const failed = failedRun(request, message, health);
        setRun(failed);
        applyRun(failed);
      } finally {
        if (generation.current === currentGeneration) setStarting(false);
      }
    },
    [applyRun, health, refreshRuns],
  );

  const resetRun = useCallback(() => {
    generation.current += 1;
    assistantId.current = null;
    clarifiedThread.current = null;
    lastRunStatus.current = null;
    setRun(null);
    setThreadId(null);
    setStarting(false);
    setAnswering(false);
    setAnswerError(null);
    setConnectionError(null);
    setComposerNotice(null);
    setClarify(null);
    setIntakeDraft(null);
    setSidebarOpen(false);
    setMessages([welcomeMessage()]);
    window.requestAnimationFrame(() => {
      document.querySelector<HTMLTextAreaElement>(".composer-input")?.focus();
    });
  }, []);

  const submitAnswers = useCallback(
    async (answers: Record<string, string>) => {
      if (!threadId) return;
      setAnswering(true);
      setAnswerError(null);
      try {
        await api.submitAnswers(threadId, answers);
        const next = await api.getRun(threadId);
        applyRun(next);
        if (next.status === "running") setPollKey((key) => key + 1);
      } catch (error) {
        setAnswerError(describeError(error));
        setPollKey((key) => key + 1);
      } finally {
        setAnswering(false);
      }
    },
    [threadId, applyRun],
  );

  const openRun = useCallback(
    async (id: string) => {
      if (busy || answering) {
        setComposerNotice(
          "I am still working on this run. Wait for it to finish, then open another.",
        );
        setSidebarOpen(false);
        return;
      }
      const currentGeneration = generation.current + 1;
      generation.current = currentGeneration;
      setStarting(true);
      setAnswerError(null);
      setComposerNotice(null);
      setConnectionError(null);
      setClarify(null);
      setIntakeDraft(null);
      clarifiedThread.current = null;
      setSidebarOpen(false);
      try {
        const loaded = await api.getRun(id);
        if (generation.current !== currentGeneration) return;
        const assistant = uid();
        assistantId.current = assistant;
        lastRunStatus.current = loaded.status;
        setMessages([
          {
            id: uid(),
            role: "user",
            createdAt: new Date(),
            kind: "request",
            request: {
              role: loaded.role,
              location: loaded.location,
              details: loaded.details,
              min_postings: loaded.min_postings,
              max_tool_calls: loaded.tool_call_cap,
            },
          },
          {
            id: assistant,
            role: "assistant",
            createdAt: new Date(),
            kind: "run",
            run: loaded,
          },
        ]);
        setThreadId(id);
        applyRun(loaded);
        if (loaded.status === "running") setPollKey((key) => key + 1);
      } catch (error) {
        if (generation.current !== currentGeneration) return;
        setComposerNotice(describeError(error));
      } finally {
        if (generation.current === currentGeneration) setStarting(false);
      }
    },
    [answering, applyRun, busy],
  );

  const handleNew = useCallback(
    async (message: AppendMessage) => {
      const text = appendText(message);
      if (!text) return;

      if (busy || answering) {
        setComposerNotice(
          "I am still working on this run. Wait for it to finish, then send again.",
        );
        return;
      }

      setComposerNotice(null);

      if (run?.status === "awaiting_answers") {
        if (!clarify) {
          setComposerNotice(
            "This run is paused but returned no questions. Start a new chat.",
          );
          return;
        }
        const question = clarify.questions[clarify.index];
        const answers = { ...clarify.answers, [question]: text };
        const nextIndex = clarify.index + 1;
        const nextMessages: StoreMessage[] = [
          {
            id: uid(),
            role: "user",
            createdAt: new Date(),
            kind: "text",
            text,
          },
        ];

        if (nextIndex < clarify.questions.length) {
          nextMessages.push({
            id: uid(),
            role: "assistant",
            createdAt: new Date(),
            kind: "text",
            text: clarify.questions[nextIndex],
          });
          setClarify({ ...clarify, index: nextIndex, answers });
          setMessages((previous) => [...previous, ...nextMessages]);
        } else {
          nextMessages.push({
            id: uid(),
            role: "assistant",
            createdAt: new Date(),
            kind: "text",
            text: "Thanks. Continuing the search.",
          });
          setClarify(null);
          setMessages((previous) => [...previous, ...nextMessages]);
          await submitAnswers(answers);
        }
        return;
      }

      const combined = intakeDraft ? `${intakeDraft}\n${text}` : text;
      const parsed = parseComposerRequest(combined, EMPTY_FORM);
      if (!parsed) {
        setIntakeDraft(combined);
        setMessages((previous) => [
          ...previous,
          {
            id: uid(),
            role: "user",
            createdAt: new Date(),
            kind: "text",
            text,
          },
          {
            id: uid(),
            role: "assistant",
            createdAt: new Date(),
            kind: "text",
            text:
              "I need a role and a market before I search. Tell me like: “Senior Data Analyst in Austin — SQL, Python, hybrid.”",
          },
        ]);
        return;
      }

      setIntakeDraft(null);
      await startRun(parsed.request);
    },
    [answering, busy, clarify, intakeDraft, run?.status, startRun, submitAnswers],
  );

  const runtime = useExternalStoreRuntime<StoreMessage>({
    messages,
    convertMessage: toThreadMessageLike,
    isRunning: busy,
    isSendDisabled: busy || answering,
    onNew: handleNew,
  });

  const actions = useMemo<RunActions>(
    () => ({
      onNew: resetRun,
      onAnswers: (answers) => {
        void submitAnswers(answers);
      },
      answering,
      answerError,
    }),
    [resetRun, submitAnswers, answering, answerError],
  );

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <RunActionsProvider value={actions}>
        <div className="app">
          <TopBar
            health={health}
            healthError={healthError}
            canReset={Boolean(run) || messages.length > 1}
            onNew={resetRun}
            sidebarOpen={sidebarOpen}
            onToggleSidebar={() => setSidebarOpen((open) => !open)}
          />
          <div className="app-body">
            <Sidebar
              runs={runs}
              activeId={threadId}
              loading={runsLoading}
              error={runsError}
              open={sidebarOpen}
              onNew={resetRun}
              onSelect={(id) => {
                void openRun(id);
              }}
              onClose={() => setSidebarOpen(false)}
            />
            {sidebarOpen && (
              <button
                type="button"
                className="sidebar-scrim"
                aria-label="Close run history"
                onClick={() => setSidebarOpen(false)}
              />
            )}
            <main className="layout">
              <ChatThread
                busy={busy}
                starting={starting}
                paused={paused}
                answerError={answerError}
                composerNotice={composerNotice}
                connectionError={connectionError}
                onRetryConnection={() => {
                  setConnectionError(null);
                  setPollKey((key) => key + 1);
                }}
              />
            </main>
          </div>
        </div>
      </RunActionsProvider>
    </AssistantRuntimeProvider>
  );
}
