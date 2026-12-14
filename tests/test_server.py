"""The browser API and the built UI served by the FastAPI app."""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from talent_scout_agent.config import Settings
from talent_scout_agent.graph import DEFAULT_MIN_POSTINGS, DEFAULT_TOOL_CALL_CAP
from talent_scout_agent.models import Brief
from talent_scout_agent.render import render_brief_markdown
from talent_scout_agent.runner import RunEvent, RunResult, ThreadNotFound
from talent_scout_agent.server import create_app


class FakeRunner:
    """Serve scripted results without a graph, a model or a database."""

    def __init__(
        self,
        *,
        start: RunResult | None = None,
        resume: RunResult | None = None,
        start_error: Exception | None = None,
        resume_error: Exception | None = None,
    ) -> None:
        self.start_result = start
        self.resume_result = resume
        self.start_error = start_error
        self.resume_error = resume_error
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.snapshots: dict[str, RunResult] = {}
        self.closed = False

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
        self.calls.append(
            (
                "start",
                {
                    "role": role,
                    "location": location,
                    "details": details,
                    "min_postings": min_postings,
                    "tool_call_cap": tool_call_cap,
                    "thread_id": thread_id,
                },
            )
        )
        if self.start_error is not None:
            raise self.start_error
        assert self.start_result is not None, "this fake has no start result"
        result = self.start_result.model_copy(
            update={"thread_id": thread_id or self.start_result.thread_id}
        )
        self.snapshots[result.thread_id] = result
        return result

    def resume(
        self,
        thread_id: str,
        answers: dict[str, str],
        *,
        min_postings: int | None = None,
        tool_call_cap: int | None = None,
    ) -> RunResult:
        self.calls.append(
            (
                "resume",
                {
                    "thread_id": thread_id,
                    "answers": dict(answers),
                    "min_postings": min_postings,
                    "tool_call_cap": tool_call_cap,
                },
            )
        )
        if self.resume_error is not None:
            raise self.resume_error
        assert self.resume_result is not None, "this fake has no resume result"
        current = self.snapshots.get(thread_id)
        result = self.resume_result.model_copy(
            update={
                "thread_id": thread_id,
                "answers": dict(answers),
                "questions_asked": list(current.questions) if current else [],
            }
        )
        self.snapshots[thread_id] = result
        return result

    def snapshot(
        self, thread_id: str, *, min_postings: int | None = None
    ) -> RunResult:
        if thread_id not in self.snapshots:
            raise ThreadNotFound(thread_id)
        return self.snapshots[thread_id]

    def close(self) -> None:
        self.closed = True


def _brief(answers: dict[str, str] | None = None) -> dict[str, Any]:
    answers = answers or {}
    data = {
        "summary": "Demand for data analysts is steady across Austin.",
        "insights": [
            {
                "text": "SQL is the most requested skill.",
                "confidence": "High",
                "evidence_count": 8,
            },
            {
                "text": "Python appears in most postings.",
                "confidence": "Medium",
                "evidence_count": 6,
            },
        ],
        "recommendations": {
            "suggested_title": "Senior Data Analyst",
            "salary_band": "USD 95,000–125,000 per year",
            "top_skills": ["SQL", "Python", "Tableau"],
        },
        "hiring_outlook": "Competitive",
        "outlook_reason": "Many employers are hiring steadily.",
        "market_context": [
            {
                "text": "Local demand is growing.",
                "sources": ["https://example.com/report"],
            }
        ],
        "run_notes": {
            "questions_asked": ["Which city?", "Which discipline?"],
            "answers_given": [
                f"{question}: {answer}" for question, answer in answers.items()
            ],
            "postings_analysed": 12,
            "assumptions": ["Assumption 1", "Assumption 2"],
            "retries": 0,
        },
    }
    return Brief(**data).model_dump()


def _markdown(answers: dict[str, str] | None = None) -> str:
    return render_brief_markdown(
        Brief(**_brief(answers)),
        role="Data Analyst",
        location="Austin, TX",
    )


def _events(*labels: str) -> list[RunEvent]:
    return [
        RunEvent(
            seq=index,
            node=f"node-{index}",
            label=label,
            kind="node",
            detail={},
        )
        for index, label in enumerate(labels, start=1)
    ]


def _completed(
    thread_id: str = "run-1", *, answers: dict[str, str] | None = None
) -> RunResult:
    return RunResult(
        thread_id=thread_id,
        status="completed",
        role="Data Analyst",
        location="Austin, TX",
        details="clear",
        min_postings=DEFAULT_MIN_POSTINGS,
        tool_call_cap=DEFAULT_TOOL_CALL_CAP,
        postings_found=12,
        analysis={
            "relevant_postings": 12,
            "distinct_employers": 8,
            "salary": {
                "currency": "USD",
                "period": "year",
                "median": 108000.0,
            },
        },
        search_plan={"titles": ["Data Analyst"], "location": "Austin, TX"},
        answers=answers or {},
        events=_events("Request received", "Search plan ready", "Brief written"),
        brief=_brief(answers),
        brief_markdown=_markdown(answers),
        assumptions=["Assumption 1", "Assumption 2"],
    )


def _paused(thread_id: str = "pause-1") -> RunResult:
    return RunResult(
        thread_id=thread_id,
        status="awaiting_answers",
        role="Data Analyst",
        location="Texas",
        questions=["Which city?", "Which discipline?"],
        questions_asked=["Which city?", "Which discipline?"],
        events=_events("Request received", "The model asked for clarification"),
        search_plan={"titles": ["Data Analyst"], "location": "Texas"},
    )


@pytest.fixture
def fake() -> FakeRunner:
    return FakeRunner(start=_completed())


def _client(runner: FakeRunner) -> TestClient:
    return TestClient(create_app(runner, inline=True))


def test_index_and_referenced_assets_are_served():
    client = _client(FakeRunner(start=_completed()))
    with client:
        response = client.get("/")
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "Talent Market Scout" in response.text

        script = re.search(r'<script[^>]+src="([^"]+)"', response.text)
        stylesheet = re.search(
            r'<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"', response.text
        )
        assert script is not None, "the built index must load a JavaScript bundle"
        assert stylesheet is not None, "the built index must load a stylesheet"

        for url in (script.group(1), stylesheet.group(1)):
            asset = client.get(url)
            assert asset.status_code == 200, url
            assert asset.content, url

        assert client.get("/assets/not-a-real-file.js").status_code == 404


def test_start_run_returns_a_snapshot_and_get_is_the_same_run(fake):
    client = _client(fake)
    with client:
        response = client.post(
            "/api/runs",
            json={
                "role": " Data Analyst ",
                "location": " Austin, TX ",
                "details": " clear ",
                "min_postings": 12,
                "max_tool_calls": 4,
            },
        )
        assert response.status_code == 202
        body = response.json()
        assert set(body) == {"thread_id", "status"}
        assert body["status"] == "completed"
        assert body["thread_id"]

        start_call = fake.calls[0]
        assert start_call[0] == "start"
        assert start_call[1]["role"] == "Data Analyst"
        assert start_call[1]["location"] == "Austin, TX"
        assert start_call[1]["details"] == "clear"
        assert start_call[1]["min_postings"] == 12
        assert start_call[1]["tool_call_cap"] == 4
        assert start_call[1]["thread_id"] == body["thread_id"]

        run = client.get(f"/api/runs/{body['thread_id']}")
        assert run.status_code == 200
        data = run.json()
        assert data["thread_id"] == body["thread_id"]
        assert data["status"] == "completed"
        assert data["brief"]["recommendations"]["suggested_title"] == (
            "Senior Data Analyst"
        )

        missing = client.get("/api/runs/no-such-thread")
        assert missing.status_code == 404
        assert missing.json()["detail"] == "no run with that thread id"


def test_run_list_is_empty_before_anything_starts():
    client = _client(FakeRunner(start=_completed()))
    with client:
        response = client.get("/api/runs")
        assert response.status_code == 200
        assert response.json() == []


def test_run_list_is_newest_first_and_reflects_status(fake):
    client = _client(fake)
    with client:
        first = client.post(
            "/api/runs", json={"role": "Data Analyst", "location": "Austin, TX"}
        )
        fake.start_result = _paused()
        second = client.post(
            "/api/runs", json={"role": "Design Lead", "location": "Berlin"}
        )
        assert first.status_code == 202
        assert second.status_code == 202

        listed = client.get("/api/runs")
        assert listed.status_code == 200
        rows = listed.json()
        assert [row["thread_id"] for row in rows] == [
            second.json()["thread_id"],
            first.json()["thread_id"],
        ]
        assert [row["status"] for row in rows] == ["awaiting_answers", "completed"]
        assert rows[0]["role"] == "Design Lead"
        assert rows[0]["location"] == "Berlin"
        assert rows[1]["role"] == "Data Analyst"
        assert rows[1]["location"] == "Austin, TX"
        created = [datetime.fromisoformat(row["created_at"]) for row in rows]
        assert created[0] >= created[1]


def test_run_list_never_leaks_run_content():
    fake = FakeRunner(start=_completed("leak-1"))
    client = _client(fake)
    with client:
        assert client.post(
            "/api/runs", json={"role": "Data Analyst", "location": "Austin, TX"}
        ).status_code == 202
        fake.start_result = _paused("leak-2")
        assert client.post(
            "/api/runs", json={"role": "Design Lead", "location": "Texas"}
        ).status_code == 202
        fake.start_error = RuntimeError("private failure detail")
        assert client.post(
            "/api/runs", json={"role": "Design Lead", "location": "Berlin"}
        ).status_code == 202

        response = client.get("/api/runs")
        assert response.status_code == 200
        rows = response.json()
        assert len(rows) == 3
        for row in rows:
            assert set(row) == {
                "thread_id",
                "role",
                "location",
                "status",
                "created_at",
            }
        # Values from the brief, the events, the questions and the failure stay out.
        assert "Demand for data analysts" not in response.text
        assert "SQL is the most requested" not in response.text
        assert "Request received" not in response.text
        assert "Which city?" not in response.text
        assert "private failure detail" not in response.text


def test_pause_answers_merge_and_renumber_events():
    start = _paused("pause-7")
    resume = _completed("pause-7", answers={"Which city?": "Berlin"})
    fake = FakeRunner(start=start, resume=resume)
    client = _client(fake)
    with client:
        created = client.post(
            "/api/runs",
            json={"role": "Data Analyst", "location": "Texas"},
        )
        assert created.status_code == 202
        assert created.json()["status"] == "awaiting_answers"
        thread_id = created.json()["thread_id"]

        paused = client.get(f"/api/runs/{thread_id}").json()
        assert paused["status"] == "awaiting_answers"
        assert paused["questions"] == ["Which city?", "Which discipline?"]
        assert [event["seq"] for event in paused["events"]] == [1, 2]

        answered = client.post(
            f"/api/runs/{thread_id}/answers",
            json={"answers": {"Which city?": " Berlin ", "Which discipline?": "Product"}},
        )
        assert answered.status_code == 202
        assert answered.json()["status"] == "completed"

        resume_call = fake.calls[-1]
        assert resume_call[0] == "resume"
        assert resume_call[1]["thread_id"] == thread_id
        assert resume_call[1]["answers"] == {
            "Which city?": "Berlin",
            "Which discipline?": "Product",
        }
        # None lets the runner keep the limits the first leg resolved.
        assert resume_call[1]["min_postings"] is None
        assert resume_call[1]["tool_call_cap"] is None

        finished = client.get(f"/api/runs/{thread_id}").json()
        assert finished["status"] == "completed"
        assert finished["answers"] == {
            "Which city?": "Berlin",
            "Which discipline?": "Product",
        }
        labels = [event["label"] for event in finished["events"]]
        assert labels[:2] == ["Request received", "The model asked for clarification"]
        assert labels[2:] == [
            "Request received",
            "Search plan ready",
            "Brief written",
        ]
        assert [event["seq"] for event in finished["events"]] == [1, 2, 3, 4, 5]

        conflict = client.post(
            f"/api/runs/{thread_id}/answers",
            json={"answers": {"Which city?": "Berlin"}},
        )
        assert conflict.status_code == 409
        assert "awaiting answers" in conflict.json()["detail"]

        unknown = client.post(
            "/api/runs/no-such-thread/answers",
            json={"answers": {"Which city?": "Berlin"}},
        )
        assert unknown.status_code == 404


def test_a_running_placeholder_carries_the_submitted_request():
    class BlockingRunner(FakeRunner):
        def __init__(self) -> None:
            super().__init__(start=_completed())
            self.release = threading.Event()
            self.started = threading.Event()

        def start(self, *args: Any, **kwargs: Any) -> RunResult:
            self.started.set()
            assert self.release.wait(5), "the test never released the run"
            return super().start(*args, **kwargs)

    runner = BlockingRunner()
    client = TestClient(create_app(runner))
    with client:
        created = client.post(
            "/api/runs",
            json={
                "role": "Data Analyst",
                "location": "Austin, TX",
                "details": "remote",
                "min_postings": 11,
                "max_tool_calls": 3,
            },
        )
        assert created.status_code == 202
        assert created.json()["status"] == "running"
        thread_id = created.json()["thread_id"]
        assert runner.started.wait(5), "the worker never started"

        running = client.get(f"/api/runs/{thread_id}").json()
        assert running["status"] == "running"
        assert running["role"] == "Data Analyst"
        assert running["location"] == "Austin, TX"
        assert running["details"] == "remote"
        assert running["min_postings"] == 11
        assert running["tool_call_cap"] == 3
        assert running["brief"] is None
        assert running["events"] == []

        runner.release.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            finished = client.get(f"/api/runs/{thread_id}").json()
            if finished["status"] != "running":
                break
            time.sleep(0.01)
        assert finished["status"] == "completed"
        assert finished["brief"]["summary"].startswith("Demand for data analysts")


def test_brief_downloads_are_available_only_after_a_brief_exists():
    fake = FakeRunner(start=_completed("brief-1"))
    client = _client(fake)
    with client:
        created = client.post(
            "/api/runs", json={"role": "Data Analyst", "location": "Austin, TX"}
        )
        assert created.status_code == 202
        thread_id = created.json()["thread_id"]

        brief = client.get(f"/api/runs/{thread_id}/brief.json")
        assert brief.status_code == 200
        assert brief.json()["summary"].startswith("Demand for data analysts")
        assert (
            brief.json()["recommendations"]["suggested_title"]
            == "Senior Data Analyst"
        )

        markdown = client.get(f"/api/runs/{thread_id}/brief.md")
        assert markdown.status_code == 200
        assert markdown.headers["content-type"].startswith("text/markdown")
        assert markdown.text.startswith("# Talent market brief")

    paused = FakeRunner(start=_paused())
    client = _client(paused)
    with client:
        created = client.post(
            "/api/runs", json={"role": "Data Analyst", "location": "Texas"}
        )
        thread_id = created.json()["thread_id"]
        assert client.get(f"/api/runs/{thread_id}/brief.json").status_code == 404
        assert client.get(f"/api/runs/{thread_id}/brief.md").status_code == 404
        assert client.get("/api/runs/no-such-thread/brief.json").status_code == 404
        assert client.get("/api/runs/no-such-thread/brief.md").status_code == 404


def test_a_worker_exception_becomes_a_failed_run():
    fake = FakeRunner(start_error=RuntimeError("the model is unavailable"))
    client = _client(fake)
    with client:
        created = client.post(
            "/api/runs", json={"role": "Data Analyst", "location": "Austin, TX"}
        )
        assert created.status_code == 202
        thread_id = created.json()["thread_id"]
        assert created.json()["status"] == "failed"

        run = client.get(f"/api/runs/{thread_id}")
        assert run.status_code == 200
        data = run.json()
        assert data["status"] == "failed"
        assert "RuntimeError: the model is unavailable" in data["error"]
        assert data["events"][-1]["kind"] == "error"
        assert data["events"][-1]["detail"]["error"] == data["error"]
        assert [event["seq"] for event in data["events"]] == list(
            range(1, len(data["events"]) + 1)
        )

        assert client.get(f"/api/runs/{thread_id}/brief.json").status_code == 404
        assert client.get(f"/api/runs/{thread_id}/brief.md").status_code == 404


def test_invalid_bodies_are_rejected_before_a_run_starts(fake):
    client = _client(fake)
    with client:
        assert client.post(
            "/api/runs", json={"role": "  ", "location": "Austin, TX"}
        ).status_code == 422
        assert client.post(
            "/api/runs", json={"role": "Data Analyst"}
        ).status_code == 422
        assert client.post(
            "/api/runs",
            json={"role": "Data Analyst", "location": "Austin, TX", "min_postings": 0},
        ).status_code == 422
        assert client.post(
            "/api/runs",
            json={
                "role": "Data Analyst",
                "location": "Austin, TX",
                "max_tool_calls": 51,
            },
        ).status_code == 422
        assert fake.calls == []

        paused = FakeRunner(start=_paused())
        client = _client(paused)
    with client:
        thread_id = client.post(
            "/api/runs", json={"role": "Data Analyst", "location": "Texas"}
        ).json()["thread_id"]
        assert client.post(
            f"/api/runs/{thread_id}/answers", json={"answers": {}}
        ).status_code == 422
        assert client.post(
            f"/api/runs/{thread_id}/answers",
            json={"answers": {"Which city?": "  "}},
        ).status_code == 422
        assert client.post(
            f"/api/runs/{thread_id}/answers", json={}
        ).status_code == 422


def test_health_reports_provider_readiness_without_secrets(monkeypatch):
    secret = "sk-test-do-not-leak-123"
    settings = Settings(
        llm_provider="openrouter",
        llm_api_key=secret,
        exa_api_key="exa-test-key",
    )
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls: settings))

    fake = FakeRunner(start=_completed())
    client = _client(fake)
    with client:
        response = client.get("/api/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["provider"] == "openrouter"
        assert body["model"]
        assert body["llm_ready"] is True
        assert body["search_ready"] is True
        assert body["min_postings"] == DEFAULT_MIN_POSTINGS
        assert body["tool_call_cap"] == DEFAULT_TOOL_CALL_CAP
        assert secret not in response.text
        assert "exa-test-key" not in response.text
        assert "api_key" not in response.text
        assert "sk-" not in response.text


def test_health_reports_missing_credentials_without_failing(monkeypatch):
    settings = Settings(llm_provider="openrouter")
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls: settings))
    monkeypatch.setattr(
        "talent_scout_agent.server.search_available", lambda _settings=None: False
    )

    client = _client(FakeRunner(start=_completed()))
    with client:
        response = client.get("/api/health")
        assert response.status_code == 200
        body = response.json()
        assert body["llm_ready"] is False
        assert body["search_ready"] is False
        assert body["provider"] == "openrouter"
        assert body["model"]
        assert "Missing LLM credentials" not in response.text


def test_a_supplied_runner_is_not_closed_by_the_app():
    fake = FakeRunner(start=_completed())
    client = _client(fake)
    with client:
        assert fake.closed is False
    assert fake.closed is False
