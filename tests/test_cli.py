"""The ``talent-scout`` command line: commands, exits and written files."""

from __future__ import annotations

import io
import json
import sys
import types

import pytest

from talent_scout_agent.cli import main
from talent_scout_agent.graph import DEFAULT_MIN_POSTINGS, DEFAULT_TOOL_CALL_CAP
from talent_scout_agent.models import Brief
from talent_scout_agent.render import render_brief_markdown
from talent_scout_agent.runner import RunResult, ThreadNotFound


def _brief(answers: dict[str, str] | None = None) -> dict:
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
        "market_context": [],
        "run_notes": {
            "questions_asked": ["Which city?", "Which discipline?"],
            "answers_given": [f"{question}: {answer}" for question, answer in answers.items()],
            "postings_analysed": 12,
            "assumptions": [f"Assumption {index}" for index in range(1, 8)],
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


def _completed(
    thread_id: str = "run-1", *, answers: dict[str, str] | None = None
) -> RunResult:
    return RunResult(
        thread_id=thread_id,
        status="completed",
        role="Data Analyst",
        location="Austin, TX",
        details="clear",
        postings_found=12,
        analysis={
            "market_currency": "USD",
            "relevant_postings": 12,
            "distinct_employers": 8,
            "salary": {
                "currency": "USD",
                "period": "year",
                "median": 108000.0,
                "p25": 95000.0,
                "p75": 125000.0,
                "disclosed": 6,
            },
        },
        search_plan={
            "titles": ["Data Analyst", "Business Analyst"],
            "location": "Austin, TX",
            "date_range_days": 30,
        },
        answers=answers or {},
        brief=_brief(answers),
        brief_markdown=_markdown(answers),
        assumptions=[f"Assumption {index}" for index in range(1, 8)],
    )


def _paused(thread_id: str = "pause-1") -> RunResult:
    return RunResult(
        thread_id=thread_id,
        status="awaiting_answers",
        role="Data Analyst",
        location="Texas",
        questions=["Which city?", "Which discipline?"],
        questions_asked=["Which city?", "Which discipline?"],
        search_plan={"titles": ["Data Analyst"], "location": "Texas"},
    )


class FakeRunner:
    """Serve scripted results without a graph, a model or a database."""

    def __init__(
        self,
        *,
        start: RunResult | None = None,
        resume: RunResult | None = None,
        snapshots: dict[str, RunResult] | None = None,
    ) -> None:
        self.start_result = start
        self.resume_result = resume
        self.snapshots = dict(snapshots or {})
        self.calls: list[tuple[str, dict[str, object]]] = []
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


@pytest.fixture(autouse=True)
def captured_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pytest has no TTY; make that explicit for every command."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))


def _run_args(*extra: str) -> list[str]:
    return [
        "run",
        "--role",
        "Data Analyst",
        "--location",
        "Austin, TX",
        "--details",
        "clear",
        *extra,
    ]


def test_run_clear_completes_and_writes_outputs(tmp_path, capsys):
    fake = FakeRunner(start=_completed("clear-1"))
    out = tmp_path / "reports"

    code = main(_run_args("--thread-id", "clear-1", "--out", str(out)), runner=fake)

    captured = capsys.readouterr()
    assert code == 0
    assert fake.closed
    assert [name for name, _ in fake.calls] == ["start"]
    assert fake.calls[0][1]["role"] == "Data Analyst"
    assert fake.calls[0][1]["location"] == "Austin, TX"

    assert "Postings found" in captured.out
    assert "12" in captured.out
    assert "108,000" in captured.out
    assert "95,000" in captured.out
    assert "125,000" in captured.out
    assert "Data Analyst, Business Analyst" in captured.out
    assert "High · 8 postings" in captured.out
    assert "SQL is the most requested skill." in captured.out
    assert "Senior Data Analyst" in captured.out
    assert "SQL, Python, Tableau" in captured.out
    assert "Hiring outlook" in captured.out
    assert "Competitive — Many employers are hiring steadily." in captured.out
    assert "Assumption 5" in captured.out
    assert "Assumption 6" not in captured.out
    assert captured.err == ""

    run_path = out / "clear-1.run.json"
    brief_path = out / "clear-1.json"
    markdown_path = out / "clear-1.md"
    assert run_path.is_file()
    assert brief_path.is_file()
    assert markdown_path.is_file()
    run = json.loads(run_path.read_text(encoding="utf-8"))
    assert run["status"] == "completed"
    assert run["thread_id"] == "clear-1"
    brief = json.loads(brief_path.read_text(encoding="utf-8"))
    assert brief["recommendations"]["suggested_title"] == "Senior Data Analyst"
    assert markdown_path.read_text(encoding="utf-8").startswith("# Talent market brief")
    assert str(run_path) in captured.out


def test_run_without_a_tty_pauses_with_resume_guidance(tmp_path, capsys):
    fake = FakeRunner(start=_paused("pause-1"))
    out = tmp_path / "reports"

    code = main(_run_args("--thread-id", "pause-1", "--out", str(out)), runner=fake)

    captured = capsys.readouterr()
    assert code == 2
    assert fake.closed
    assert [name for name, _ in fake.calls] == ["start"]
    assert "pause-1" in captured.out
    assert "1. Which city?" in captured.out
    assert "2. Which discipline?" in captured.out
    assert "talent-scout resume" in captured.out
    assert "--state-db" in captured.out

    run_path = out / "pause-1.run.json"
    assert run_path.is_file()
    assert json.loads(run_path.read_text(encoding="utf-8"))["status"] == (
        "awaiting_answers"
    )
    assert not (out / "pause-1.json").exists()
    assert not (out / "pause-1.md").exists()
    assert str(run_path) in captured.out


def test_answers_flag_resumes_inline(capsys):
    answers = {"Which city?": "Austin", "Which discipline?": "Analytics"}
    fake = FakeRunner(
        start=_paused("answers-1"),
        resume=_completed("answers-1", answers=answers),
    )

    code = main(
        _run_args(
            "--thread-id", "answers-1", "--answers", json.dumps(answers)
        ),
        runner=fake,
    )

    captured = capsys.readouterr()
    assert code == 0
    assert [name for name, _ in fake.calls] == ["start", "resume"]
    resumed = fake.calls[1][1]
    assert resumed["thread_id"] == "answers-1"
    assert resumed["answers"] == answers
    assert "Austin" in captured.out
    assert "Analytics" in captured.out
    assert "SQL is the most requested skill." in captured.out


def test_json_output_is_only_the_run_result(capsys):
    fake = FakeRunner(start=_completed("json-1"))

    code = main(_run_args("--thread-id", "json-1", "--json"), runner=fake)

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["status"] == "completed"
    assert payload["thread_id"] == "json-1"
    assert payload["brief"]["hiring_outlook"] == "Competitive"
    assert captured.out.lstrip().startswith("{")
    assert "Postings found" not in captured.out
    assert "Files written" not in captured.out
    assert captured.err == ""


def test_markdown_flag_prints_the_brief(capsys):
    fake = FakeRunner(start=_completed("markdown-1"))

    code = main(_run_args("--thread-id", "markdown-1", "--markdown"), runner=fake)

    captured = capsys.readouterr()
    assert code == 0
    assert "## Summary" in captured.out
    assert "## Hiring outlook" in captured.out


def test_resume_reads_answers_file_and_writes_outputs(tmp_path, capsys):
    answers = {"Which city?": "Austin", "Which discipline?": "Analytics"}
    fake = FakeRunner(
        resume=_completed("file-1", answers=answers),
        snapshots={"file-1": _paused("file-1")},
    )
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(json.dumps(answers), encoding="utf-8")
    out = tmp_path / "reports"

    code = main(
        [
            "resume",
            "file-1",
            "--answers-file",
            str(answers_path),
            "--out",
            str(out),
        ],
        runner=fake,
    )

    captured = capsys.readouterr()
    assert code == 0
    assert fake.calls[0][0] == "resume"
    assert fake.calls[0][1]["answers"] == answers
    assert "Austin" in captured.out
    assert (out / "file-1.run.json").is_file()
    assert (out / "file-1.json").is_file()
    assert (out / "file-1.md").is_file()


def test_resume_unknown_thread_exits_cleanly(capsys):
    fake = FakeRunner(snapshots={})

    code = main(["resume", "missing"], runner=fake)

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "no saved run for thread 'missing'" in captured.err
    assert "Traceback" not in captured.err
    assert fake.closed


def test_resume_a_finished_thread_explains_and_exits_1(capsys):
    fake = FakeRunner(snapshots={"done-1": _completed("done-1")})

    code = main(["resume", "done-1"], runner=fake)

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "nothing to resume" in captured.err
    assert "completed" in captured.err
    assert "Traceback" not in captured.err


def test_show_json_markdown_and_unknown(capsys):
    fake = FakeRunner(snapshots={"show-1": _completed("show-1")})

    code = main(["show", "show-1", "--json"], runner=fake)

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["thread_id"] == "show-1"
    assert payload["status"] == "completed"

    code = main(["show", "show-1", "--markdown"], runner=fake)

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.startswith("# Talent market brief")

    unknown = FakeRunner(snapshots={})
    code = main(["show", "missing"], runner=unknown)

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "no saved run for thread 'missing'" in captured.err
    assert "Traceback" not in captured.err


def test_serve_delegates_to_the_server(monkeypatch):
    calls: dict[str, object] = {}
    module = types.ModuleType("talent_scout_agent.server")

    def fake_run_server(
        *, host: str, port: int, open_browser: bool
    ) -> int:
        calls.update(host=host, port=port, open_browser=open_browser)
        return 0

    module.run_server = fake_run_server
    monkeypatch.setitem(sys.modules, "talent_scout_agent.server", module)

    code = main(["serve", "--host", "0.0.0.0", "--port", "9123", "--no-open"])

    assert code == 0
    assert calls == {"host": "0.0.0.0", "port": 9123, "open_browser": False}

    calls.clear()
    code = main(["serve"])

    assert code == 0
    assert calls == {"host": "127.0.0.1", "port": 8000, "open_browser": True}


def test_invalid_answers_json_exits_cleanly(capsys):
    fake = FakeRunner(start=_completed("bad-1"))

    code = main(_run_args("--answers", "{not json"), runner=fake)

    captured = capsys.readouterr()
    assert code == 1
    assert fake.calls == []
    assert captured.out == ""
    assert "not valid JSON" in captured.err
    assert "Traceback" not in captured.err


def test_blank_role_is_rejected_before_the_runner_starts(capsys):
    fake = FakeRunner(start=_completed("blank-1"))

    code = main(
        ["run", "--role", "  ", "--location", "Austin"], runner=fake
    )

    captured = capsys.readouterr()
    assert code == 1
    assert fake.calls == []
    assert captured.out == ""
    assert "--role must not be empty" in captured.err


def test_interactive_blank_answer_becomes_not_sure(monkeypatch, capsys):
    class Tty(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", Tty(""))
    monkeypatch.setattr("builtins.input", lambda _prompt="": "")
    answers = {"Which city?": "Not sure", "Which discipline?": "Not sure"}
    fake = FakeRunner(
        start=_paused("interactive-1"),
        resume=_completed("interactive-1", answers=answers),
    )

    code = main(_run_args("--thread-id", "interactive-1"), runner=fake)

    captured = capsys.readouterr()
    assert code == 0
    assert [name for name, _ in fake.calls] == ["start", "resume"]
    assert fake.calls[1][1]["answers"] == answers
    assert "Not sure" in captured.out


def test_json_paused_run_keeps_stdout_machine_readable(capsys):
    fake = FakeRunner(start=_paused("json-pause-1"))

    code = main(_run_args("--thread-id", "json-pause-1", "--json"), runner=fake)

    captured = capsys.readouterr()
    assert code == 2
    payload = json.loads(captured.out)
    assert payload["status"] == "awaiting_answers"
    assert payload["questions"] == ["Which city?", "Which discipline?"]
    assert "Talent market run" not in captured.out
    assert "json-pause-1" in captured.err
    assert "1. Which city?" in captured.err
    assert "talent-scout resume" in captured.err


def test_failed_run_reports_one_line_and_writes_the_run(tmp_path, capsys):
    failed = RunResult(
        thread_id="failed-1",
        status="failed",
        role="Data Analyst",
        location="Austin, TX",
        error="RuntimeError: model exploded",
    )
    fake = FakeRunner(start=failed)
    out = tmp_path / "reports"

    code = main(_run_args("--thread-id", "failed-1", "--out", str(out)), runner=fake)

    captured = capsys.readouterr()
    assert code == 1
    assert "No brief was written." in captured.out
    assert captured.err.strip() == "error: RuntimeError: model exploded"
    assert "Traceback" not in captured.err
    run_path = out / "failed-1.run.json"
    assert run_path.is_file()
    assert json.loads(run_path.read_text(encoding="utf-8"))["status"] == "failed"
    assert not (out / "failed-1.json").exists()
    assert not (out / "failed-1.md").exists()


@pytest.mark.parametrize("use_flag", [True, False])
def test_run_builds_and_closes_a_sqlite_runner(
    monkeypatch, tmp_path, use_flag
):
    state_db = tmp_path / "state" / "checkpoints.sqlite"
    captured: dict[str, object] = {}

    class SqliteRunner:
        def __init__(
            self,
            *,
            checkpointer: object,
            min_postings: int | None = None,
            tool_call_cap: int | None = None,
        ) -> None:
            captured.update(
                checkpointer=checkpointer,
                min_postings=min_postings,
                tool_call_cap=tool_call_cap,
                runner=self,
            )
            self.closed = False

        def start(self, *_args, **_kwargs) -> RunResult:
            return _completed("sqlite-1")

        def close(self) -> None:
            self.closed = True

    checkpoints: list[object] = []
    monkeypatch.setattr("talent_scout_agent.cli.Runner", SqliteRunner)
    monkeypatch.setattr(
        "talent_scout_agent.cli.sqlite_checkpointer",
        lambda path: checkpoints.append(path) or "checkpointer",
    )
    if use_flag:
        argv = _run_args("--thread-id", "sqlite-1", "--state-db", str(state_db))
    else:
        monkeypatch.setenv("TALENT_SCOUT_STATE_DB", str(state_db))
        argv = _run_args("--thread-id", "sqlite-1")

    code = main(argv)

    assert code == 0
    assert checkpoints == [state_db]
    assert captured["checkpointer"] == "checkpointer"
    assert captured["min_postings"] == DEFAULT_MIN_POSTINGS
    assert captured["tool_call_cap"] == DEFAULT_TOOL_CALL_CAP
    assert captured["runner"].closed
