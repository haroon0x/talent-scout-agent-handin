"""Run sessions shared by the CLI and the web UI.

LangGraph runs synchronously and pauses with ``interrupt()``. This module owns
that lifecycle: start a thread, stream node updates as small progress events,
report the questions when the graph pauses, and resume the same thread with
answers. Both surfaces render the same :class:`RunResult`, so the CLI and the
UI cannot drift apart.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from talent_scout_agent.graph import (
    DEFAULT_MIN_POSTINGS,
    DEFAULT_TOOL_CALL_CAP,
    build_graph,
)
from talent_scout_agent.models import Brief
from talent_scout_agent.render import render_brief_markdown

RunStatus = Literal["running", "awaiting_answers", "completed", "failed"]
EventKind = Literal["node", "interrupt", "done", "error"]

TERMINAL_STATUSES = {"awaiting_answers", "completed", "failed"}


class ThreadNotFound(LookupError):
    """No checkpoint exists for this thread id."""


class RunEvent(BaseModel):
    """One progress step, phrased for a person."""

    seq: int
    node: str
    label: str
    kind: EventKind = "node"
    detail: dict[str, Any] = Field(default_factory=dict)


class RunResult(BaseModel):
    """Everything a CLI or UI needs to render one invocation."""

    thread_id: str
    status: RunStatus
    role: str
    location: str
    details: str = ""
    min_postings: int = DEFAULT_MIN_POSTINGS
    tool_call_cap: int = DEFAULT_TOOL_CALL_CAP
    questions: list[str] = Field(default_factory=list)
    questions_asked: list[str] = Field(default_factory=list)
    answers: dict[str, str] = Field(default_factory=dict)
    events: list[RunEvent] = Field(default_factory=list)
    postings_found: int = 0
    retry_count: int = 0
    analysis: dict[str, Any] = Field(default_factory=dict)
    search_plan: dict[str, Any] = Field(default_factory=dict)
    source_reports: list[dict[str, Any]] = Field(default_factory=list)
    research_sources: list[dict[str, str]] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    tool_errors: list[str] = Field(default_factory=list)
    brief: dict[str, Any] | None = None
    brief_markdown: str | None = None
    error: str | None = None


def new_thread_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


def sqlite_checkpointer(db_path: str | Path) -> Any:
    """A persistent checkpointer, so a CLI run can pause and resume later."""
    from langgraph.checkpoint.sqlite import SqliteSaver

    path = Path(db_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), check_same_thread=False)
    saver = SqliteSaver(connection)
    saver.setup()
    return saver


def _interrupt_questions(chunk: dict[str, Any]) -> list[str]:
    questions: list[str] = []
    for item in chunk.get("__interrupt__") or ():
        value = getattr(item, "value", item)
        if isinstance(value, dict):
            for question in value.get("questions") or []:
                text = str(question).strip()
                if text:
                    questions.append(text)
    return questions


def _node_event(node: str, delta: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A short human label and a bounded detail payload for one node update."""
    if node == "intake":
        return "Request received", {}
    if node == "assess_clarity":
        clarity = delta.get("clarity") or {}
        needs = bool(clarity.get("needs_clarification"))
        return (
            "The model is checking whether the request is clear"
            if not needs
            else "The model asked for clarification",
            {"needs_clarification": needs},
        )
    if node == "clarify":
        answers = delta.get("clarifying_answers") or {}
        return "Clarifying answers recorded", {"answered": len(answers)}
    if node == "plan":
        plan = delta.get("search_plan") or {}
        return (
            "Search plan ready",
            {
                "titles": plan.get("titles") or [],
                "location": plan.get("location"),
                "date_range_days": plan.get("date_range_days"),
            },
        )
    if node == "fetch":
        postings = delta.get("postings") or []
        reports = delta.get("source_reports") or []
        return (
            f"Gathered {len(postings)} postings",
            {
                "postings": len(postings),
                "sources": [
                    {"source": report.get("source"), "kept": report.get("kept", 0)}
                    for report in reports
                ],
            },
        )
    if node == "broaden":
        return (
            f"Broadening the search (retry {delta.get('retry_count', '?')})",
            {"retry_count": delta.get("retry_count")},
        )
    if node == "analyze":
        facts = delta.get("analysis") or {}
        salary = facts.get("salary") or {}
        return (
            f"Analysed {facts.get('relevant_postings', 0)} relevant postings",
            {
                "relevant_postings": facts.get("relevant_postings", 0),
                "distinct_employers": facts.get("distinct_employers", 0),
                "median": salary.get("median"),
                "currency": salary.get("currency"),
                "skill_batches": facts.get("skill_batches", 0),
            },
        )
    if node == "research":
        pages = delta.get("research_pages") or []
        return (
            f"Read {len(pages)} external source{'s' if len(pages) != 1 else ''}",
            {"pages": len(pages)},
        )
    if node == "brief":
        brief = delta.get("brief") or {}
        return (
            "Brief written",
            {
                "outlook": brief.get("hiring_outlook"),
                "insights": len(brief.get("insights") or []),
            },
        )
    return f"Finished {node}", {}


def _research_sources(values: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {
            "title": str(page.get("title") or ""),
            "url": str(page.get("url") or ""),
            "provider": str(page.get("provider") or ""),
        }
        for page in values.get("research_pages") or []
        if page.get("url")
    ]


def _pending_questions(state: Any) -> list[str]:
    questions: list[str] = []
    for item in getattr(state, "interrupts", None) or ():
        value = getattr(item, "value", None)
        if not isinstance(value, dict):
            continue
        for question in value.get("questions") or []:
            text = str(question).strip()
            if text:
                questions.append(text)
    return questions


def _result_from_state(
    thread_id: str,
    state: Any,
    events: list[RunEvent],
    *,
    status: RunStatus,
    min_postings: int,
    error: str | None = None,
) -> RunResult:
    values = dict(getattr(state, "values", None) or {})
    clarity = values.get("clarity") or {}
    brief = values.get("brief")
    if values.get("run_status") == "failed":
        status = "failed"
        error = error or (
            str(values.get("run_error")) if values.get("run_error") else None
        )
    markdown = values.get("brief_markdown")
    if brief and not markdown:
        try:
            markdown = render_brief_markdown(
                Brief(**brief),
                role=str(values.get("role") or ""),
                location=str(values.get("location") or ""),
            )
        except Exception:  # noqa: BLE001 - an old checkpoint may not fit the schema
            markdown = None
    if brief and status not in {"failed", "awaiting_answers"}:
        status = "completed"
    if not values:
        raise ThreadNotFound(thread_id)

    return RunResult(
        thread_id=thread_id,
        status=status,
        role=str(values.get("role") or ""),
        location=str(values.get("location") or ""),
        details=str(values.get("details") or ""),
        min_postings=int(values.get("min_postings") or min_postings),
        tool_call_cap=int(values.get("tool_call_cap") or DEFAULT_TOOL_CALL_CAP),
        questions=_pending_questions(state),
        questions_asked=[str(q) for q in clarity.get("questions") or []],
        answers={
            str(key): str(value)
            for key, value in (values.get("clarifying_answers") or {}).items()
        },
        events=events,
        postings_found=len(values.get("postings") or []),
        retry_count=int(values.get("retry_count") or 0),
        analysis=values.get("analysis") or {},
        search_plan=values.get("search_plan") or {},
        source_reports=values.get("source_reports") or [],
        research_sources=_research_sources(values),
        assumptions=[str(item) for item in values.get("assumptions") or []],
        tool_errors=[str(item) for item in values.get("tool_errors") or []],
        brief=brief,
        brief_markdown=markdown,
        error=error,
    )


class Runner:
    """Own the graph, checkpoint threads and turn updates into RunResults."""

    def __init__(
        self,
        *,
        model: Any = None,
        checkpointer: Any = None,
        min_postings: int | None = None,
        tool_call_cap: int | None = None,
        graph_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._model = model
        self._checkpointer = checkpointer or MemorySaver()
        self._graph_factory = graph_factory or build_graph
        self._default_min_postings = (
            DEFAULT_MIN_POSTINGS if min_postings is None else int(min_postings)
        )
        self._default_tool_call_cap = (
            DEFAULT_TOOL_CALL_CAP if tool_call_cap is None else int(tool_call_cap)
        )
        self._graphs: dict[tuple[int, int], Any] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self._closed = False

    # -- lifecycle -------------------------------------------------------

    def _graph(self, min_postings: int, tool_call_cap: int) -> Any:
        key = (min_postings, tool_call_cap)
        with self._guard:
            if key not in self._graphs:
                self._graphs[key] = self._graph_factory(
                    model=self._model,
                    checkpointer=self._checkpointer,
                    min_postings=min_postings,
                    tool_call_cap=tool_call_cap,
                )
            return self._graphs[key]

    def _thread_lock(self, thread_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(thread_id, threading.Lock())

    def close(self) -> None:
        """Close a SQLite checkpointer connection, if this runner owns one."""
        if self._closed:
            return
        self._closed = True
        connection = getattr(self._checkpointer, "conn", None)
        if connection is not None:
            try:
                connection.close()
            except Exception:  # noqa: BLE001 - closing is best effort
                pass

    # -- commands --------------------------------------------------------

    def start(
        self,
        role: str,
        location: str,
        details: str = "",
        *,
        min_postings: int | None = None,
        tool_call_cap: int | None = None,
        thread_id: str | None = None,
    ) -> RunResult:
        role = (role or "").strip()
        location = (location or "").strip()
        if not role:
            raise ValueError("role is required")
        if not location:
            raise ValueError("location is required")
        thread = thread_id or new_thread_id()
        resolved_min = (
            self._default_min_postings if min_postings is None else int(min_postings)
        )
        resolved_cap = (
            self._default_tool_call_cap
            if tool_call_cap is None
            else int(tool_call_cap)
        )
        with self._thread_lock(thread):
            state = self._graph(resolved_min, resolved_cap).get_state(
                self._config(thread)
            )
            if state.values:
                raise ValueError(f"thread {thread!r} already has a run")
            return self._advance(
                thread,
                {
                    "role": role,
                    "location": location,
                    "details": (details or "").strip(),
                    "min_postings": resolved_min,
                    "tool_call_cap": resolved_cap,
                },
                min_postings=resolved_min,
                tool_call_cap=resolved_cap,
            )

    def resume(
        self,
        thread_id: str,
        answers: dict[str, str],
        *,
        min_postings: int | None = None,
        tool_call_cap: int | None = None,
    ) -> RunResult:
        if not answers:
            raise ValueError("answers must not be empty")
        with self._thread_lock(thread_id):
            current = self.snapshot(thread_id, min_postings=min_postings)
            if current.status != "awaiting_answers":
                raise ValueError(
                    f"thread {thread_id!r} is {current.status}, not awaiting answers"
                )
            return self._advance(
                thread_id,
                Command(resume={str(k): str(v) for k, v in answers.items()}),
                min_postings=min_postings
                if min_postings is not None
                else current.min_postings,
                tool_call_cap=tool_call_cap
                if tool_call_cap is not None
                else current.tool_call_cap,
            )

    def snapshot(
        self, thread_id: str, *, min_postings: int | None = None
    ) -> RunResult:
        graph = self._graph(
            self._default_min_postings if min_postings is None else int(min_postings),
            self._default_tool_call_cap,
        )
        state = graph.get_state(self._config(thread_id))
        if not state.values:
            raise ThreadNotFound(thread_id)
        values = dict(getattr(state, "values", None) or {})
        interrupted = bool(state.interrupts)
        if values.get("run_status") == "failed":
            status: RunStatus = "failed"
        elif interrupted:
            status = "awaiting_answers"
        elif state.next:
            status = "running"
        else:
            status = "completed"
        return _result_from_state(
            thread_id,
            state,
            [],
            status=status,
            min_postings=self._default_min_postings
            if min_postings is None
            else int(min_postings),
        )

    # -- internals -------------------------------------------------------

    @staticmethod
    def _config(thread_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": thread_id}}

    def _advance(
        self,
        thread_id: str,
        graph_input: Any,
        *,
        min_postings: int | None,
        tool_call_cap: int | None,
    ) -> RunResult:
        resolved_min = (
            self._default_min_postings if min_postings is None else int(min_postings)
        )
        resolved_cap = (
            self._default_tool_call_cap
            if tool_call_cap is None
            else int(tool_call_cap)
        )
        graph = self._graph(resolved_min, resolved_cap)
        config = self._config(thread_id)
        events: list[RunEvent] = []
        questions: list[str] = []
        status: RunStatus = "running"
        error: str | None = None

        def add(node: str, label: str, kind: EventKind, detail: dict[str, Any]) -> None:
            events.append(
                RunEvent(
                    seq=len(events) + 1,
                    node=node,
                    label=label,
                    kind=kind,
                    detail=detail,
                )
            )

        try:
            for chunk in graph.stream(graph_input, config, stream_mode="updates"):
                if "__interrupt__" in chunk:
                    questions = _interrupt_questions(chunk)
                    add(
                        "clarify",
                        "Waiting for your answers"
                        if questions
                        else "Waiting for input",
                        "interrupt",
                        {"questions": questions},
                    )
                    continue
                for node, delta in chunk.items():
                    label, detail = _node_event(node, delta or {})
                    add(node, label, "node", detail)
        except Exception as exc:  # noqa: BLE001 - surfaces as a failed run
            error = f"{type(exc).__name__}: {exc}"
            add("error", "The run failed", "error", {"error": error})
            status = "failed"
            try:
                # A failure leaves next pointing at the failed node, so a
                # later snapshot would otherwise look like a running run.
                graph.update_state(
                    config, {"run_status": "failed", "run_error": error}
                )
            except Exception:  # noqa: BLE001 - best effort on a custom graph
                pass
        else:
            state = graph.get_state(config)
            if questions or state.interrupts:
                status = "awaiting_answers"
            else:
                status = "completed"
                add("done", "Brief ready", "done", {})
            return _result_from_state(
                thread_id,
                state,
                events,
                status=status,
                min_postings=resolved_min,
                error=error,
            )

        state = graph.get_state(config)
        if not state.values:
            raise RuntimeError(error or "the graph failed before producing a state")
        return _result_from_state(
            thread_id,
            state,
            events,
            status="failed",
            min_postings=resolved_min,
            error=error,
        )
