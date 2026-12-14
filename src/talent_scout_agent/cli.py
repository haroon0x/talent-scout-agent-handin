"""The ``talent-scout`` command line.

``run`` starts a market scan, pauses when the graph asks questions, and can
answer them inline or leave a resumable thread. ``resume`` continues a paused
thread, ``show`` reads one back, and ``serve`` starts the web UI. Every command
goes through :class:`talent_scout_agent.runner.Runner`, the same session layer
the web UI uses, so both surfaces render identical results.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from talent_scout_agent.graph import DEFAULT_MIN_POSTINGS, DEFAULT_TOOL_CALL_CAP
from talent_scout_agent.models import Brief
from talent_scout_agent.render import render_brief_markdown
from talent_scout_agent.runner import (
    Runner,
    RunResult,
    ThreadNotFound,
    sqlite_checkpointer,
)

DEFAULT_STATE_DB = ".talent-scout/checkpoints.sqlite"
STATUS_LABELS = {
    "running": "running",
    "awaiting_answers": "awaiting answers",
    "completed": "completed",
    "failed": "failed",
}
LABEL_WIDTH = 18


class _CliError(Exception):
    """A problem worth one line on stderr, never a traceback."""


class _Style:
    """Bold section headings, only when the person's terminal can show it."""

    def __init__(self, enabled: bool) -> None:
        self._enabled = enabled

    def bold(self, text: str) -> str:
        if not self._enabled:
            return text
        return f"\x1b[1m{text}\x1b[0m"


@dataclass(frozen=True)
class _Output:
    """Where a command writes files and how it phrases its result."""

    state_db: Path
    out_dir: Path | None
    as_json: bool
    markdown: bool
    color: bool


# ---------------------------------------------------------------------------
# parser and dispatch


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be an integer") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _port(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be an integer") from None
    if not 1 <= value <= 65535:
        raise argparse.ArgumentTypeError("must be between 1 and 65535")
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="talent-scout",
        description="Scan a job market and write a grounded talent-market brief.",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    run = commands.add_parser("run", help="start a new market scan")
    run.add_argument("--role", required=True, help="the role to research")
    run.add_argument("--location", required=True, help="the market to search")
    run.add_argument("--details", default="", help="extra context for the model")
    run.add_argument(
        "--min-postings",
        type=_positive_int,
        default=DEFAULT_MIN_POSTINGS,
        metavar="N",
        help=f"relevant postings wanted before analysis (default {DEFAULT_MIN_POSTINGS})",
    )
    run.add_argument(
        "--max-tool-calls",
        type=_positive_int,
        default=DEFAULT_TOOL_CALL_CAP,
        metavar="N",
        help=f"search and read calls allowed per fetch (default {DEFAULT_TOOL_CALL_CAP})",
    )
    run.add_argument("--thread-id", metavar="ID", help="reuse a specific thread id")
    _add_state_db(run)
    _add_output_flags(run, out=True)
    run.add_argument(
        "--answers",
        metavar="JSON",
        help='answers to clarifying questions, e.g. {"Which city?": "Austin"}',
    )
    run.set_defaults(handler=_run)

    resume = commands.add_parser("resume", help="continue a thread waiting for answers")
    resume.add_argument("thread_id", metavar="THREAD_ID")
    _add_state_db(resume)
    _add_output_flags(resume, out=True)
    answers = resume.add_mutually_exclusive_group()
    answers.add_argument(
        "--answers",
        metavar="JSON",
        help='answers as a JSON object, e.g. {"Which city?": "Austin"}',
    )
    answers.add_argument(
        "--answers-file",
        metavar="FILE",
        help="a JSON file holding an answers object",
    )
    resume.set_defaults(handler=_resume)

    show = commands.add_parser("show", help="read a saved thread")
    show.add_argument("thread_id", metavar="THREAD_ID")
    _add_state_db(show)
    _add_output_flags(show, out=False)
    show.set_defaults(handler=_show)

    serve = commands.add_parser("serve", help="start the web UI")
    serve.add_argument("--host", default="127.0.0.1", help="interface to listen on")
    serve.add_argument("--port", type=_port, default=8000, help="port to listen on")
    serve.add_argument(
        "--no-open",
        action="store_true",
        help="do not open a browser window",
    )
    serve.set_defaults(handler=_serve)
    return parser


def _add_state_db(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--state-db",
        metavar="PATH",
        help=f"SQLite checkpoint file (default $TALENT_SCOUT_STATE_DB or {DEFAULT_STATE_DB})",
    )


def _add_output_flags(parser: argparse.ArgumentParser, *, out: bool) -> None:
    if out:
        parser.add_argument(
            "--out",
            metavar="DIR",
            help="write the run, brief and Markdown files to this directory",
        )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="print only machine-readable JSON to stdout",
    )
    parser.add_argument(
        "--markdown",
        action="store_true",
        help="also print the brief's Markdown",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="never use ANSI styling",
    )


def main(argv: list[str] | None = None, *, runner: Runner | None = None) -> int:
    """Run the command line and return a process exit code.

    A supplied ``runner`` is used instead of opening the SQLite state database,
    and is closed before returning. It exists so tests can avoid LLM calls.
    """
    try:
        args = _build_parser().parse_args(argv)
    except SystemExit as exc:  # argparse exits for --help and usage errors
        return 0 if exc.code in (0, None) else 1

    try:
        return int(args.handler(args, runner))
    except _CliError as exc:
        print(f"error: {_single_line(exc)}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {_single_line(exc)}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - normal use must not show a traceback
        print(f"error: {type(exc).__name__}: {_single_line(exc)}", file=sys.stderr)
        return 1


def _single_line(error: object) -> str:
    text = " ".join(str(error).split())
    return text or type(error).__name__


def _serve(args: argparse.Namespace, _runner: Runner | None) -> int:
    # Imported here: the server module is optional for CLI-only use.
    from talent_scout_agent.server import run_server

    run_server(host=args.host, port=args.port, open_browser=not args.no_open)
    return 0


# ---------------------------------------------------------------------------
# commands


def _run(args: argparse.Namespace, injected: Runner | None) -> int:
    role = (args.role or "").strip()
    location = (args.location or "").strip()
    if not role:
        raise _CliError("--role must not be empty")
    if not location:
        raise _CliError("--location must not be empty")
    answers = (
        _answers_from_json(args.answers, source="--answers")
        if args.answers is not None
        else None
    )
    options = _output_options(args)

    with _session(args, injected) as runner:
        result = runner.start(
            role,
            location,
            (args.details or "").strip(),
            min_postings=args.min_postings,
            tool_call_cap=args.max_tool_calls,
            thread_id=args.thread_id,
        )
        if result.status == "awaiting_answers":
            answers = _answers_for_pause(result, answers, options)
            if answers is not None:
                result = runner.resume(
                    result.thread_id,
                    answers,
                    min_postings=args.min_postings,
                    tool_call_cap=args.max_tool_calls,
                )
        return _finish(result, options)


def _resume(args: argparse.Namespace, injected: Runner | None) -> int:
    answers = _option_answers(args)
    options = _output_options(args)

    with _session(args, injected) as runner:
        result = _snapshot(runner, args.thread_id)
        if result.status != "awaiting_answers":
            raise _CliError(
                f"thread {args.thread_id!r} is {result.status}, so there is "
                "nothing to resume; use `talent-scout show "
                f"{shlex.quote(args.thread_id)}` to read it"
            )
        answers = _answers_for_pause(result, answers, options)
        if answers is None:
            return _finish(result, options)
        return _finish(runner.resume(args.thread_id, answers), options)


def _show(args: argparse.Namespace, injected: Runner | None) -> int:
    options = _output_options(args)
    with _session(args, injected) as runner:
        result = _snapshot(runner, args.thread_id)
    if options.as_json:
        print(result.model_dump_json(indent=2))
        return 0
    if options.markdown:
        markdown = _markdown_for(result)
        if not markdown:
            raise _CliError(
                f"thread {args.thread_id!r} has no saved Markdown brief"
            )
        print(markdown.rstrip())
        return 0
    _print_human(result, options, [])
    return 0


def _snapshot(runner: Runner, thread_id: str) -> RunResult:
    try:
        return runner.snapshot(thread_id)
    except ThreadNotFound:
        raise _CliError(f"no saved run for thread {thread_id!r}") from None


@contextmanager
def _session(
    args: argparse.Namespace, injected: Runner | None
) -> Iterator[Runner]:
    """Yield the injected runner, or one backed by ``--state-db``, and close it."""
    runner = injected if injected is not None else _make_runner(args)
    try:
        yield runner
    finally:
        runner.close()


def _make_runner(args: argparse.Namespace) -> Runner:
    checkpointer = sqlite_checkpointer(_state_db_path(args.state_db))
    if args.command == "run":
        return Runner(
            checkpointer=checkpointer,
            min_postings=args.min_postings,
            tool_call_cap=args.max_tool_calls,
        )
    return Runner(checkpointer=checkpointer)


def _state_db_path(value: str | None) -> Path:
    raw = (value or os.getenv("TALENT_SCOUT_STATE_DB") or "").strip()
    return Path(raw or DEFAULT_STATE_DB).expanduser()


def _output_options(args: argparse.Namespace) -> _Output:
    out = getattr(args, "out", None)
    return _Output(
        state_db=_state_db_path(getattr(args, "state_db", None)),
        out_dir=Path(out).expanduser() if out else None,
        as_json=bool(getattr(args, "as_json", False)),
        markdown=bool(getattr(args, "markdown", False)),
        color=not getattr(args, "no_color", False) and _stdout_is_tty(),
    )


def _finish(result: RunResult, options: _Output) -> int:
    paths = (
        _write_outputs(result, options.out_dir)
        if options.out_dir is not None
        else []
    )
    if options.as_json:
        print(result.model_dump_json(indent=2))
        if result.status == "awaiting_answers":
            _print_pause(result, options, file=sys.stderr)
        elif result.status == "failed":
            print(
                f"error: {_single_line(result.error or 'the run failed')}",
                file=sys.stderr,
            )
    else:
        _print_human(result, options, paths)
        if result.status == "failed":
            print(
                f"error: {_single_line(result.error or 'the run failed')}",
                file=sys.stderr,
            )
    return _exit_code(result.status)


def _exit_code(status: str) -> int:
    if status == "completed":
        return 0
    if status == "awaiting_answers":
        return 2
    return 1


# ---------------------------------------------------------------------------
# answers and terminal input


def _option_answers(args: argparse.Namespace) -> dict[str, str] | None:
    if getattr(args, "answers", None) is not None:
        return _answers_from_json(args.answers, source="--answers")
    if getattr(args, "answers_file", None) is not None:
        return _answers_from_file(args.answers_file)
    return None


def _answers_from_json(text: str, *, source: str) -> dict[str, str]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise _CliError(
            f"{source} is not valid JSON: {exc.msg} "
            f"(line {exc.lineno}, column {exc.colno})"
        ) from None
    if not isinstance(payload, dict):
        raise _CliError(
            f"{source} must be a JSON object mapping questions to answers"
        )
    answers = {str(key): str(value) for key, value in payload.items()}
    if not answers:
        raise _CliError(f"{source} must contain at least one answer")
    return answers


def _answers_from_file(path: str) -> dict[str, str]:
    file = Path(path).expanduser()
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise _CliError(f"could not read answers file {file}: {reason}") from None
    return _answers_from_json(text, source=f"answers file {file}")


def _answers_for_pause(
    result: RunResult, supplied: dict[str, str] | None, options: _Output
) -> dict[str, str] | None:
    if supplied is not None:
        return supplied
    if not options.as_json and _stdin_is_tty():
        return _prompt_answers(result.questions)
    return None


def _prompt_answers(questions: list[str]) -> dict[str, str]:
    if not questions:
        raise _CliError("the run is waiting for answers but recorded no questions")
    print('Answer the questions below. Press Enter to say "Not sure".')
    answers: dict[str, str] = {}
    for question in questions:
        try:
            raw = input(f"  {question} ")
        except EOFError:
            raw = ""
        answers[question] = raw.strip() or "Not sure"
    return answers


def _stdin_is_tty() -> bool:
    try:
        return bool(sys.stdin.isatty())
    except Exception:  # noqa: BLE001 - a captured stdin may not answer
        return False


def _stdout_is_tty() -> bool:
    try:
        return bool(sys.stdout.isatty())
    except Exception:  # noqa: BLE001 - a captured stdout may not answer
        return False


def _resume_command(thread_id: str, options: _Output) -> str:
    parts = ["talent-scout", "resume", thread_id, "--state-db", str(options.state_db)]
    if options.out_dir is not None:
        parts.extend(["--out", str(options.out_dir)])
    return " ".join(shlex.quote(part) for part in parts)


# ---------------------------------------------------------------------------
# human-readable output


def _print_human(
    result: RunResult, options: _Output, paths: list[Path]
) -> None:
    style = _Style(options.color)
    title = (
        "Talent market brief"
        if result.status == "completed"
        else "Talent market run"
    )
    subject = " — ".join(part for part in (result.role, result.location) if part)
    print(style.bold(f"{title}: {subject}" if subject else title))
    print(_field("Thread", result.thread_id))
    print(_field("Status", STATUS_LABELS.get(result.status, result.status)))
    if result.details:
        print(_field("Details", result.details))

    if result.status == "awaiting_answers":
        print()
        _print_pause(result, options, file=sys.stdout, include_thread=False)
        _print_paths(paths)
        return

    _print_search(result, style)
    if result.answers:
        print()
        print(style.bold("Clarifications"))
        for question, answer in result.answers.items():
            print(f"  {question} → {answer}")

    if result.status == "failed":
        print()
        print(style.bold("Failure"))
        print("  No brief was written.")
        _print_paths(paths)
        return

    _print_brief(result, style)
    if options.markdown:
        markdown = _markdown_for(result)
        if markdown:
            print()
            print(markdown.rstrip())
    _print_paths(paths)


def _field(label: str, value: object) -> str:
    return f"  {label:<{LABEL_WIDTH}}{value}"


def _print_pause(
    result: RunResult,
    options: _Output,
    *,
    file: TextIO,
    include_thread: bool = True,
) -> None:
    if include_thread:
        print(f"Thread: {result.thread_id}", file=file)
    print("The run is waiting for a few details:", file=file)
    _print_questions(result.questions, file=file)
    print("Resume this thread with:", file=file)
    print(f"  {_resume_command(result.thread_id, options)}", file=file)


def _print_questions(questions: list[str], *, file: TextIO) -> None:
    if not questions:
        print("  (no questions were recorded)", file=file)
        return
    for index, question in enumerate(questions, start=1):
        print(f"  {index}. {question}", file=file)


def _print_paths(paths: list[Path]) -> None:
    if not paths:
        return
    print()
    print("Files written:")
    for path in paths:
        print(f"  {path}")


def _print_search(result: RunResult, style: _Style) -> None:
    facts = result.analysis or {}
    plan = result.search_plan or {}
    print()
    print(style.bold("Search"))
    print(_field("Postings found", result.postings_found))
    relevant = facts.get("relevant_postings")
    if relevant is not None and relevant != result.postings_found:
        print(_field("Relevant postings", relevant))
    titles = [str(title) for title in plan.get("titles") or [] if str(title).strip()]
    print(_field("Titles", ", ".join(titles) if titles else "not recorded"))
    print(
        _field(
            "Location",
            plan.get("location") or result.location or "not recorded",
        )
    )
    print(_field("Salary", _salary_summary(facts)))


def _salary_summary(facts: dict) -> str:
    salary = facts.get("salary") or {}
    currency = str(salary.get("currency") or facts.get("market_currency") or "").strip()
    median = _number(salary.get("median"))
    p25 = _number(salary.get("p25"))
    p75 = _number(salary.get("p75"))
    if median is None and p25 is None and p75 is None:
        return "not disclosed in these postings"

    parts: list[str] = []
    if median is not None:
        parts.append(f"median {_money(median, currency)}")
    if p25 is not None:
        parts.append(f"p25 {_money(p25, currency)}")
    if p75 is not None:
        parts.append(f"p75 {_money(p75, currency)}")
    line = " · ".join(parts) + " per year"
    disclosed = _number(salary.get("disclosed"))
    if disclosed:
        count = int(disclosed)
        line += f" ({count} posting{'s' if count != 1 else ''} disclosed)"
    return line


def _number(value: object) -> float | None:
    if value is None:
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _money(value: float, currency: str) -> str:
    text = f"{value:,.0f}"
    return f"{currency} {text}" if currency else text


def _print_brief(result: RunResult, style: _Style) -> None:
    brief = result.brief or {}
    if not brief:
        print()
        print(style.bold("Brief"))
        print("  No brief was produced.")
        return

    summary = str(brief.get("summary") or "").strip()
    if summary:
        print()
        print(style.bold("Summary"))
        print(f"  {summary}")

    insights = brief.get("insights") or []
    print()
    print(style.bold("Insights"))
    if not insights:
        print("  No model-written insights were recorded.")
    for index, insight in enumerate(insights, start=1):
        text = str(insight.get("text") or "").strip()
        confidence = str(insight.get("confidence") or "unknown")
        evidence = _number(insight.get("evidence_count")) or 0.0
        count = int(evidence)
        print(
            f"  {index}. [{confidence} · {count} "
            f"posting{'s' if count != 1 else ''}] {text}"
        )

    recommendations = brief.get("recommendations") or {}
    skills = [
        str(skill) for skill in recommendations.get("top_skills") or [] if skill
    ]
    print()
    print(style.bold("Recommendations"))
    print(_field("Suggested title", recommendations.get("suggested_title") or "not recorded"))
    print(_field("Salary band", recommendations.get("salary_band") or "not recorded"))
    print(_field("Top skills", ", ".join(skills) if skills else "none recorded"))

    print()
    print(style.bold("Hiring outlook"))
    outlook = str(brief.get("hiring_outlook") or "Unknown")
    reason = str(brief.get("outlook_reason") or "").strip()
    print(f"  {outlook}{' — ' + reason if reason else ''}")

    notes = brief.get("run_notes") or {}
    raw_assumptions = notes.get("assumptions") or result.assumptions or []
    assumptions = [
        str(item).strip() for item in raw_assumptions if str(item).strip()
    ][:5]
    if assumptions:
        print()
        print(style.bold("Assumptions"))
        for item in assumptions:
            print(f"  - {item}")


# ---------------------------------------------------------------------------
# output files


def _write_outputs(result: RunResult, directory: Path) -> list[Path]:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        run_path = directory / f"{result.thread_id}.run.json"
        run_path.write_text(
            result.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        paths = [run_path]
        if result.brief is not None:
            brief_path = directory / f"{result.thread_id}.json"
            brief_path.write_text(
                json.dumps(result.brief, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            paths.append(brief_path)
            markdown = _markdown_for(result)
            if markdown:
                markdown_path = directory / f"{result.thread_id}.md"
                markdown_path.write_text(
                    markdown.rstrip() + "\n", encoding="utf-8"
                )
                paths.append(markdown_path)
        return paths
    except OSError as exc:
        raise _CliError(f"could not write outputs to {directory}: {exc}") from None


def _markdown_for(result: RunResult) -> str | None:
    if result.brief_markdown:
        return result.brief_markdown
    if not result.brief:
        return None
    try:
        return render_brief_markdown(
            Brief(**result.brief),
            role=result.role,
            location=result.location,
        )
    except Exception:  # noqa: BLE001 - an old checkpoint may not fit the schema
        return None


if __name__ == "__main__":
    raise SystemExit(main())
