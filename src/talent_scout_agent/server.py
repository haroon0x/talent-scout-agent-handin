"""HTTP API and browser UI for the Talent Market Scout.

The browser and the CLI share one :class:`~talent_scout_agent.runner.Runner`.
This module keeps the browser's view of each run in memory: a run is visible
as soon as it starts (``status="running"``), progress events from a paused
start and its later resume form one renumbered timeline, and an exception in a
worker becomes a readable ``failed`` run rather than a server error.

``create_app(..., inline=True)`` executes runs on the request thread, which
makes the HTTP surface deterministic for tests. The default runs them in
daemon threads so the UI can poll while a search is in progress.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
import webbrowser
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from talent_scout_agent.config import Settings
from talent_scout_agent.graph import DEFAULT_MIN_POSTINGS, DEFAULT_TOOL_CALL_CAP
from talent_scout_agent.llm import PROVIDERS, resolve_model
from talent_scout_agent.runner import (
    RunEvent,
    RunResult,
    RunStatus,
    Runner,
    ThreadNotFound,
    new_thread_id,
)
from talent_scout_agent.web import search_available

logger = logging.getLogger(__name__)

WEBUI_DIR = Path(__file__).with_name("webui")


# ---------------------------------------------------------------------------
# request and response bodies


class StartRunRequest(BaseModel):
    """The intake form, as sent by the browser."""

    role: str = Field(min_length=1, max_length=200)
    location: str = Field(min_length=1, max_length=200)
    details: str = Field(default="", max_length=4000)
    min_postings: int | None = Field(default=None, ge=1, le=500)
    max_tool_calls: int | None = Field(default=None, ge=1, le=50)

    @field_validator("role", "location")
    @classmethod
    def _required_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must not be blank")
        return text

    @field_validator("details")
    @classmethod
    def _trimmed_details(cls, value: str) -> str:
        return value.strip()


class AnswersRequest(BaseModel):
    """Answers keyed by the question text the run paused on."""

    answers: dict[str, str]

    @field_validator("answers")
    @classmethod
    def _non_empty_answers(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned = {
            str(question).strip(): str(answer).strip()
            for question, answer in value.items()
        }
        cleaned = {
            question: answer
            for question, answer in cleaned.items()
            if question and answer
        }
        if not cleaned:
            raise ValueError("provide at least one non-empty answer")
        return cleaned


class HealthResponse(BaseModel):
    """Readiness for the browser, with no credentials in it."""

    status: str = "ok"
    provider: str
    model: str | None
    llm_ready: bool
    search_ready: bool
    min_postings: int
    tool_call_cap: int


class RunSummary(BaseModel):
    """One row in the history sidebar. Never carries run content."""

    thread_id: str
    role: str
    location: str
    status: RunStatus
    created_at: datetime


class RunStateConflict(RuntimeError):
    """The run is not in a state that accepts this action."""


@dataclass
class _StoredRun:
    thread_id: str
    request: StartRunRequest
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    status: RunStatus = "running"
    result: RunResult | None = None
    events: list[RunEvent] = field(default_factory=list)
    error: str | None = None


def _error_text(exc: Exception) -> str:
    """A concise failure message, never a traceback."""
    message = str(exc).strip()
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


class RunStore:
    """Thread-safe, in-memory view of the runs this server has started.

    A run is registered before its worker begins, so a poll immediately after
    ``POST /api/runs`` sees the submitted request. Events from the first leg
    and from a later resume are appended to one list and renumbered, so the UI
    always renders a single timeline.
    """

    def __init__(
        self,
        runner: Runner,
        *,
        default_min_postings: int = DEFAULT_MIN_POSTINGS,
        owns_runner: bool = False,
    ) -> None:
        self._runner = runner
        self._default_min_postings = int(default_min_postings)
        self._owns_runner = owns_runner
        self._runs: dict[str, _StoredRun] = {}
        self._guard = threading.RLock()

    def close(self) -> None:
        """Close a runner this server created, if it owns one."""
        if self._owns_runner:
            self._runner.close()

    def create(
        self, request: StartRunRequest, *, thread_id: str | None = None
    ) -> RunResult:
        """Register a running run and return its first snapshot."""
        thread = thread_id or new_thread_id()
        with self._guard:
            if thread in self._runs:
                raise ValueError(f"thread {thread!r} is already running")
            self._runs[thread] = _StoredRun(thread_id=thread, request=request)
            return self._snapshot(self._runs[thread])

    def snapshot(self, thread_id: str) -> RunResult:
        """The current view of a run. Raises :class:`ThreadNotFound`."""
        with self._guard:
            return self._snapshot(self._require(thread_id))

    def list(self) -> list[RunSummary]:
        """Every run this process knows, newest first, with no run content."""
        with self._guard:
            runs = list(reversed(self._runs.values()))
            runs.sort(key=lambda run: run.created_at, reverse=True)
            return [
                RunSummary(
                    thread_id=run.thread_id,
                    role=run.request.role,
                    location=run.request.location,
                    status=run.status,
                    created_at=run.created_at,
                )
                for run in runs
            ]

    def start(self, thread_id: str) -> None:
        """Run the first leg on this thread. Never raises."""
        with self._guard:
            request = self._require(thread_id).request
            role = request.role
            location = request.location
            details = request.details
            min_postings = request.min_postings
            max_tool_calls = request.max_tool_calls
        try:
            result = self._runner.start(
                role,
                location,
                details,
                min_postings=min_postings,
                tool_call_cap=max_tool_calls,
                thread_id=thread_id,
            )
        except Exception as exc:  # noqa: BLE001 - becomes a failed run
            logger.exception("run %s failed to start", thread_id)
            self.fail(thread_id, _error_text(exc))
        else:
            self.record(thread_id, result)

    def claim_resume(self, thread_id: str) -> None:
        """Atomically move an awaiting run to running, or raise."""
        with self._guard:
            run = self._require(thread_id)
            if run.status != "awaiting_answers":
                raise RunStateConflict(
                    f"run {thread_id!r} is {run.status}, not awaiting answers"
                )
            run.status = "running"
            run.error = None

    def resume(self, thread_id: str, answers: dict[str, str]) -> None:
        """Run the paused leg on this thread. Never raises."""
        with self._guard:
            request = self._require(thread_id).request
            min_postings = request.min_postings
            max_tool_calls = request.max_tool_calls
        try:
            result = self._runner.resume(
                thread_id,
                answers,
                min_postings=min_postings,
                tool_call_cap=max_tool_calls,
            )
        except Exception as exc:  # noqa: BLE001 - becomes a failed run
            logger.exception("run %s failed to resume", thread_id)
            self.fail(thread_id, _error_text(exc))
        else:
            self.record(thread_id, result)

    def record(self, thread_id: str, result: RunResult) -> None:
        """Merge a finished leg's events and result into the stored run."""
        with self._guard:
            run = self._require(thread_id)
            next_seq = len(run.events) + 1
            for event in result.events:
                run.events.append(
                    event.model_copy(update={"seq": next_seq}, deep=True)
                )
                next_seq += 1
            run.result = result
            run.status = result.status
            run.error = result.error

    def fail(self, thread_id: str, error: str) -> None:
        """Record a worker crash as a readable failed run."""
        message = (error or "the run failed").strip()
        with self._guard:
            run = self._require(thread_id)
            run.status = "failed"
            run.error = message
            run.events.append(
                RunEvent(
                    seq=len(run.events) + 1,
                    node="error",
                    label="The run failed",
                    kind="error",
                    detail={"error": message},
                )
            )

    def _require(self, thread_id: str) -> _StoredRun:
        run = self._runs.get(thread_id)
        if run is None:
            raise ThreadNotFound(thread_id)
        return run

    def _snapshot(self, run: _StoredRun) -> RunResult:
        events = [event.model_copy(deep=True) for event in run.events]
        if run.result is not None:
            return run.result.model_copy(
                update={
                    "status": run.status,
                    "error": run.error,
                    "events": events,
                }
            )
        min_postings = (
            run.request.min_postings
            if run.request.min_postings is not None
            else self._default_min_postings
        )
        tool_call_cap = (
            run.request.max_tool_calls
            if run.request.max_tool_calls is not None
            else DEFAULT_TOOL_CALL_CAP
        )
        return RunResult(
            thread_id=run.thread_id,
            status=run.status,
            role=run.request.role,
            location=run.request.location,
            details=run.request.details,
            min_postings=min_postings,
            tool_call_cap=tool_call_cap,
            events=events,
            error=run.error,
        )


# ---------------------------------------------------------------------------
# application factory


def create_app(runner: Runner | None = None, *, inline: bool = False) -> FastAPI:
    """Build the FastAPI app that serves the JSON API and the browser UI.

    ``inline=True`` runs start and resume synchronously, so a test never has to
    sleep or poll. The default launches daemon threads and returns 202 while
    the UI polls the run. A runner passed in stays owned by the caller; the
    one this factory creates is closed on shutdown.
    """
    owns_runner = runner is None
    store = RunStore(runner or Runner(), owns_runner=owns_runner)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        store.close()

    app = FastAPI(
        title="Talent Market Scout",
        description="Grounded hiring briefs with a human-in-the-loop pause.",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.run_store = store
    app.state.inline = inline

    def launch(work: Callable[[], None]) -> None:
        if inline:
            work()
            return
        threading.Thread(
            target=work, name="talent-scout-run", daemon=True
        ).start()

    def current(thread_id: str) -> RunResult:
        try:
            return store.snapshot(thread_id)
        except ThreadNotFound as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="no run with that thread id",
            ) from exc

    @app.post("/api/runs", status_code=status.HTTP_202_ACCEPTED)
    def start_run(request: StartRunRequest) -> dict[str, str]:
        """Register a run, start it, and return its id and current status."""
        created = store.create(request)
        thread_id = created.thread_id
        launch(lambda: store.start(thread_id))
        return {"thread_id": thread_id, "status": current(thread_id).status}

    @app.get("/api/runs/{thread_id}", response_model=RunResult)
    def get_run(thread_id: str) -> RunResult:
        """The full public result for one run."""
        return current(thread_id)

    @app.get("/api/runs", response_model=list[RunSummary])
    def list_runs() -> list[RunSummary]:
        """Summaries of every run this server has started, newest first."""
        return store.list()

    @app.post(
        "/api/runs/{thread_id}/answers", status_code=status.HTTP_202_ACCEPTED
    )
    def submit_answers(
        thread_id: str, request: AnswersRequest
    ) -> dict[str, str]:
        """Resume a paused run with the browser's answers."""
        try:
            store.claim_resume(thread_id)
        except ThreadNotFound as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="no run with that thread id",
            ) from exc
        except RunStateConflict as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        answers = request.answers
        launch(lambda: store.resume(thread_id, answers))
        return {"thread_id": thread_id, "status": current(thread_id).status}

    @app.get("/api/runs/{thread_id}/brief.json")
    def get_brief_json(thread_id: str) -> dict[str, Any]:
        """The structured brief, once the model has written one."""
        run = current(thread_id)
        if run.brief is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="this run has no brief yet",
            )
        return run.brief

    @app.get("/api/runs/{thread_id}/brief.md")
    def get_brief_markdown(thread_id: str) -> Response:
        """The same brief as Markdown, for reading or saving."""
        run = current(thread_id)
        if not run.brief_markdown:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="this run has no brief yet",
            )
        return Response(content=run.brief_markdown, media_type="text/markdown")

    @app.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        """Provider, model and search readiness; never a key or a network call."""
        settings = Settings.from_env()
        provider_name = settings.llm_provider
        descriptor = PROVIDERS.get(provider_name)
        model = settings.llm_model or (
            descriptor.default_model if descriptor is not None else None
        )
        llm_ready = False
        try:
            resolved = resolve_model(settings)
        except Exception:  # noqa: BLE001 - a missing key is a status, not a 500
            pass
        else:
            provider_name = resolved.provider.name
            model = resolved.model
            llm_ready = True
        try:
            search_ready = search_available(settings)
        except Exception:  # noqa: BLE001 - settings problems are a status too
            search_ready = False
        return HealthResponse(
            provider=provider_name,
            model=model,
            llm_ready=llm_ready,
            search_ready=search_ready,
            min_postings=DEFAULT_MIN_POSTINGS,
            tool_call_cap=DEFAULT_TOOL_CALL_CAP,
        )

    # The static mount comes last so every API route above wins. ``html=True``
    # serves webui/index.html for "/" and for unknown browser paths.
    app.mount("/", StaticFiles(directory=WEBUI_DIR, html=True), name="webui")
    return app


# ---------------------------------------------------------------------------
# server entry point


def _browser_url(host: str, port: int) -> str:
    browse = "127.0.0.1" if host in {"", "0.0.0.0", "::"} else host
    if ":" in browse:
        browse = f"[{browse}]"
    return f"http://{browse}:{port}"


def _open_when_ready(host: str, port: int, url: str) -> None:
    """Wait until the socket accepts a connection, then open the browser."""
    connect_host = "127.0.0.1" if host in {"", "0.0.0.0", "::"} else host
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((connect_host, port), timeout=0.25):
                break
        except OSError:
            time.sleep(0.2)
    webbrowser.open(url)


def run_server(
    host: str = "127.0.0.1", port: int = 8000, open_browser: bool = False
) -> None:
    """Serve the API and UI with uvicorn. The CLI calls this signature."""
    import uvicorn

    url = _browser_url(host, port)
    if host not in {"127.0.0.1", "localhost", "::1", ""}:
        print(
            "Warning: the web UI has no authentication. Do not expose it to an "
            "untrusted network."
        )
    print(f"Talent Market Scout: {url}")
    if open_browser:
        threading.Thread(
            target=_open_when_ready,
            args=(host, port, url),
            name="talent-scout-browser",
            daemon=True,
        ).start()
    uvicorn.run(create_app(), host=host, port=port)
