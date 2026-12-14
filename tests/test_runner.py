"""Run sessions: pause, resume, persistence and progress events."""

from typing import TypedDict

import pytest
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from talent_scout_agent.runner import Runner, ThreadNotFound, sqlite_checkpointer


class MiniState(TypedDict, total=False):
    role: str
    location: str
    details: str
    min_postings: int
    tool_call_cap: int
    clarity: dict
    clarifying_answers: dict
    search_plan: dict
    postings: list
    analysis: dict
    brief: dict
    brief_markdown: str
    retry_count: int
    run_status: str
    run_error: str | None


def build_mini_graph(*, checkpointer=None, **_kwargs):
    graph = StateGraph(MiniState)
    graph.add_node("intake", lambda state: {**state, "postings": []})
    graph.add_node(
        "assess_clarity",
        lambda state: {
            "clarity": {
                "needs_clarification": state.get("details") != "clear",
                "questions": ["Which city?", "Which discipline?"],
            }
        },
    )
    graph.add_node(
        "clarify",
        lambda state: {
            "clarifying_answers": interrupt(
                {"questions": state["clarity"]["questions"]}
            )
        },
    )
    graph.add_node(
        "plan",
        lambda state: {"search_plan": {"titles": [state["role"]]}},
    )
    graph.add_node(
        "analyze",
        lambda state: {
            "postings": [{"title": "Data Analyst"} for _ in range(12)],
            "analysis": {
                "relevant_postings": 12,
                "distinct_employers": 8,
                "salary": {"median": 100000, "currency": "USD", "disclosed": 6},
            },
        },
    )
    graph.add_node(
        "brief",
        lambda state: {
            "brief": {
                "summary": "A brief.",
                "insights": [],
                "recommendations": {
                    "suggested_title": "Data Analyst",
                    "salary_band": "USD 100,000",
                    "top_skills": [],
                },
                "hiring_outlook": "Competitive",
                "outlook_reason": "Many employers.",
                "market_context": [],
                "run_notes": {
                    "questions_asked": state.get("clarity", {}).get("questions", []),
                    "answers_given": [
                        f"{k}: {v}"
                        for k, v in (state.get("clarifying_answers") or {}).items()
                    ],
                    "postings_analysed": 12,
                    "assumptions": [],
                    "retries": 0,
                },
            },
            "brief_markdown": "# Talent market brief\n\nA brief.\n",
        },
    )
    graph.add_edge(START, "intake")
    graph.add_edge("intake", "assess_clarity")
    graph.add_conditional_edges(
        "assess_clarity",
        lambda state: "clarify"
        if state["clarity"]["needs_clarification"]
        else "plan",
        {"clarify": "clarify", "plan": "plan"},
    )
    graph.add_edge("clarify", "plan")
    graph.add_edge("plan", "analyze")
    graph.add_edge("analyze", "brief")
    graph.add_edge("brief", END)
    return graph.compile(checkpointer=checkpointer)


def runner(**kwargs) -> Runner:
    return Runner(graph_factory=build_mini_graph, **kwargs)


def test_clear_request_finishes_with_events_and_a_brief():
    result = runner().start(
        "Data Analyst", "Austin, Texas", "clear", thread_id="clear-1"
    )

    assert result.status == "completed"
    assert result.questions == []
    assert result.answers == {}
    assert result.postings_found == 12
    assert result.brief["summary"] == "A brief."
    assert result.brief_markdown.startswith("# Talent market brief")
    labels = [event.label for event in result.events]
    assert labels[0] == "Request received"
    assert "Search plan ready" in labels
    assert "Analysed 12 relevant postings" in labels
    assert labels[-1] == "Brief ready"
    assert [event.seq for event in result.events] == list(
        range(1, len(result.events) + 1)
    )


def test_ambiguous_request_pauses_then_resumes_on_the_same_thread():
    service = runner()
    paused = service.start(
        "Data Analyst", "Texas", min_postings=7, thread_id="pause-1"
    )

    assert paused.status == "awaiting_answers"
    assert paused.min_postings == 7
    assert paused.questions == ["Which city?", "Which discipline?"]
    assert paused.brief is None
    assert paused.events[-1].kind == "interrupt"
    assert service.snapshot("pause-1").status == "awaiting_answers"

    done = service.resume(
        "pause-1", {"Which city?": "Austin", "Which discipline?": "Analytics"}
    )

    assert done.status == "completed"
    assert done.questions == []
    assert done.min_postings == 7
    assert done.questions_asked == ["Which city?", "Which discipline?"]
    assert done.answers == {
        "Which city?": "Austin",
        "Which discipline?": "Analytics",
    }
    assert done.brief["run_notes"]["answers_given"] == [
        "Which city?: Austin",
        "Which discipline?: Analytics",
    ]
    assert done.events[0].node == "clarify"


def test_resuming_a_finished_thread_is_rejected():
    service = runner()
    service.start("Data Analyst", "Austin", "clear", thread_id="done-1")

    with pytest.raises(ValueError, match="not awaiting answers"):
        service.resume("done-1", {"Which city?": "Austin"})


def test_start_validates_the_request_and_the_thread():
    service = runner()
    with pytest.raises(ValueError, match="role is required"):
        service.start("", "Austin")
    with pytest.raises(ValueError, match="location is required"):
        service.start("Data Analyst", "  ")

    service.start("Data Analyst", "Austin", "clear", thread_id="taken")
    with pytest.raises(ValueError, match="already has a run"):
        service.start("Data Analyst", "Austin", "clear", thread_id="taken")


def test_unknown_thread_is_not_found():
    with pytest.raises(ThreadNotFound):
        runner().snapshot("missing")


def test_a_paused_thread_survives_a_new_runner_with_sqlite(tmp_path):
    path = tmp_path / "state" / "checkpoints.sqlite"
    first = runner(checkpointer=sqlite_checkpointer(path), min_postings=12)
    paused = first.start("Data Analyst", "Texas", thread_id="persisted")
    assert paused.status == "awaiting_answers"
    first.close()

    second = runner(checkpointer=sqlite_checkpointer(path), min_postings=12)
    try:
        assert second.snapshot("persisted").questions == [
            "Which city?",
            "Which discipline?",
        ]
        done = second.resume(
            "persisted", {"Which city?": "Austin", "Which discipline?": "Analytics"}
        )
        assert done.status == "completed"
        assert done.answers["Which city?"] == "Austin"
    finally:
        second.close()


def test_a_node_failure_is_reported_as_a_failed_run():
    def broken_factory(*, checkpointer=None, **_kwargs):
        graph = StateGraph(MiniState)
        graph.add_node("intake", lambda state: {"role": state.get("role", "")})
        graph.add_node(
            "assess_clarity",
            lambda state: (_ for _ in ()).throw(RuntimeError("model exploded")),
        )
        graph.add_edge(START, "intake")
        graph.add_edge("intake", "assess_clarity")
        graph.add_edge("assess_clarity", END)
        return graph.compile(checkpointer=checkpointer)

    service = Runner(graph_factory=broken_factory)
    result = service.start("Data Analyst", "Austin", thread_id="broken")

    assert result.status == "failed"
    assert result.error == "RuntimeError: model exploded"
    assert result.events[-1].kind == "error"

    later = service.snapshot("broken")
    assert later.status == "failed"
    assert later.error == "RuntimeError: model exploded"
