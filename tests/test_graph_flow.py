"""End-to-end graph flow through the shared Runner with a scripted model."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from langchain_core.messages import AIMessage

from talent_scout_agent import graph
from talent_scout_agent.models import (
    BriefDraft,
    BroadenRequest,
    ClarityVerdict,
    Insight,
    JobPosting,
    Recommendations,
    SearchPlan,
)
from talent_scout_agent.runner import Runner


class _Structured:
    def __init__(self, model: "ScriptedModel"):
        self.model = model

    def invoke(self, messages):
        if not self.model.structured:
            raise AssertionError("unexpected structured call")
        schema, value = self.model.structured.pop(0)
        assert isinstance(value, schema), (schema, value)
        self.model.structured_calls.append(schema.__name__)
        return value


class _Bound:
    def __init__(self, model: "ScriptedModel"):
        self.model = model

    def invoke(self, messages):
        self.model.tool_calls += 1
        return AIMessage(content="DONE")


class ScriptedModel:
    def __init__(self, structured):
        self.structured = list(structured)
        self.structured_calls: list[str] = []
        self.tool_calls = 0

    def with_structured_output(self, schema, method=None):
        return _Structured(self)

    def bind_tools(self, tools, tool_choice=None):
        return _Bound(self)


def zero_posting_model(clarity: ClarityVerdict):
    return ScriptedModel(
        [
            (ClarityVerdict, clarity),
            (
                SearchPlan,
                SearchPlan(
                    titles=["Data Analyst"],
                    location="Austin, Texas",
                    date_range_days=30,
                    target_count=3,
                ),
            ),
            (
                BroadenRequest,
                BroadenRequest(
                    titles=["Data Analyst", "Business Analyst"],
                    date_range_days=60,
                    reason="The first pass was thin.",
                ),
            ),
            (
                BroadenRequest,
                BroadenRequest(
                    titles=["Data Analyst", "Business Analyst", "Reporting Analyst"],
                    date_range_days=120,
                    reason="Still thin; widen once more.",
                ),
            ),
            (
                BriefDraft,
                BriefDraft(
                    summary="No postings were found, so the brief is directional only.",
                    insights=[
                        Insight(
                            text="No postings were returned by the available sources.",
                            confidence="Low",
                            evidence_count=0,
                        ),
                        Insight(
                            text="The search was widened twice without new results.",
                            confidence="Low",
                            evidence_count=0,
                        ),
                        Insight(
                            text="A salary band cannot be set from zero disclosures.",
                            confidence="Low",
                            evidence_count=0,
                        ),
                    ],
                    recommendations=Recommendations(
                        suggested_title="Data Analyst",
                        salary_band="Not enough disclosed salary data to set a band",
                        top_skills=[],
                    ),
                    hiring_outlook="Hard to fill",
                    outlook_reason="The sources returned no evidence for this market.",
                    assumptions=["Zero postings is a source failure, not a pay signal."],
                ),
            ),
        ]
    )


def test_real_graph_pauses_and_resumes_through_the_runner(monkeypatch):
    monkeypatch.setattr(graph, "search_available", lambda: False)
    model = zero_posting_model(
        ClarityVerdict(
            needs_clarification=True,
            questions=["Which city in Texas?", "Which kind of analyst?"],
        )
    )
    runner = Runner(model=model, min_postings=3)

    paused = runner.start(
        "Data Analyst", "Texas", thread_id="e2e-ambiguous"
    )

    assert paused.status == "awaiting_answers"
    assert paused.questions == ["Which city in Texas?", "Which kind of analyst?"]
    assert paused.brief is None
    assert model.structured_calls == ["ClarityVerdict"]

    done = runner.resume(
        "e2e-ambiguous",
        {"Which city in Texas?": "Austin", "Which kind of analyst?": "Data"},
    )

    assert done.status == "completed"
    assert done.questions == []
    assert done.answers["Which city in Texas?"] == "Austin"
    assert done.postings_found == 0
    assert done.retry_count == 2
    assert done.min_postings == 3
    assert done.brief["insights"][0]["confidence"] == "Low"
    assert done.brief["recommendations"]["suggested_title"] == "Data Analyst"
    assert done.brief_markdown.startswith("# Talent market brief: Data Analyst — Texas")
    assert model.structured_calls == [
        "ClarityVerdict",
        "SearchPlan",
        "BroadenRequest",
        "BroadenRequest",
        "BriefDraft",
    ]
    assert model.tool_calls == 3  # one fetch round per search attempt
    nodes = [event.node for event in done.events]
    assert nodes[0] == "clarify"
    assert nodes.count("fetch") == 3
    assert nodes.count("broaden") == 2
    assert nodes[-1] == "done"
    assert any(
        event.kind == "node" and event.node == "research" for event in done.events
    )
    assert any("Search broadened" in item for item in done.assumptions)
    assert any("Web research skipped" in item for item in done.assumptions)
    assert any(
        "Very few postings" in item
        for item in done.brief["run_notes"]["assumptions"]
    )


def test_real_graph_skips_the_pause_for_a_clear_request(monkeypatch):
    monkeypatch.setattr(graph, "search_available", lambda: False)
    model = zero_posting_model(ClarityVerdict(needs_clarification=False, questions=[]))
    runner = Runner(model=model, min_postings=3)

    result = runner.start("Data Analyst", "Austin, Texas", thread_id="e2e-clear")

    assert result.status == "completed"
    assert result.questions == []
    assert result.questions_asked == []
    assert result.events[0].node == "intake"
    assert all(event.kind != "interrupt" for event in result.events)
    assert "clarify" not in [event.node for event in result.events]
    assert model.structured_calls[0] == "ClarityVerdict"
    assert result.brief["hiring_outlook"] == "Hard to fill"


def test_tool_results_for_the_model_are_compact():
    """The model gets counts and previews, never whole posting descriptions."""
    payload = {
        "postings": [
            {
                "title": "Data Analyst",
                "employer": "Acme",
                "location": "Austin, TX",
                "description": "x" * 5000,
            }
        ],
        "sources": [{"source": "himalayas", "kept": 1}],
        "errors": [],
    }
    summary = json.loads(graph._tool_result_for_model("search_jobs", payload))
    assert summary["postings_returned"] == 1
    assert summary["titles"][0]["title"] == "Data Analyst"
    assert "description" not in json.dumps(summary)

    page = {
        "url": "https://example.com/pay",
        "title": "Pay report",
        "provider": "jina",
        "text": "y" * 5000,
        "error": None,
    }
    preview = json.loads(graph._tool_result_for_model("read_page", page))
    assert preview["chars_read"] == 5000
    assert len(preview["preview"]) == graph.MODEL_PREVIEW_CHARS
    assert "y" * 1000 not in json.dumps(preview)


def test_fetch_merges_previous_and_new_postings_across_a_broaden(monkeypatch):
    """A second fetch round must keep the first round's evidence."""

    class _Bound:
        def __init__(self) -> None:
            self.calls = 0

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_jobs",
                            "args": {"query": "Business Analyst", "location": "Austin"},
                            "id": "call-1",
                        }
                    ],
                )
            return AIMessage(content="DONE")

    class _Model:
        def bind_tools(self, tools, tool_choice=None):
            return _Bound()

    class _FakeSearch:
        def invoke(self, args):
            new = JobPosting(
                source="fake",
                source_id="new-1",
                title="Business Analyst",
                employer="NewCo",
                location="Austin",
            )
            return json.dumps(
                {
                    "postings": [new.model_dump()],
                    "sources": [{"source": "fake", "kept": 1, "error": None}],
                    "errors": [],
                }
            )

    monkeypatch.setattr(graph, "search_jobs", _FakeSearch())
    previous = JobPosting(
        source="himalayas",
        source_id="old-1",
        title="Data Analyst",
        employer="OldCo",
        location="Austin",
    )
    state = {
        "search_plan": {"titles": ["Data Analyst"], "location": "Austin"},
        "postings": [previous.model_dump()],
        "source_reports": [{"source": "himalayas", "kept": 1, "error": None}],
        "tool_calls": [],
        "tool_errors": [],
        "assumptions": [],
    }

    result = graph.fetch_postings(state, _Model(), tool_call_cap=3)

    titles = {posting["title"] for posting in result["postings"]}
    assert titles == {"Data Analyst", "Business Analyst"}
    assert {report["source"] for report in result["source_reports"]} == {
        "himalayas",
        "fake",
    }


def test_postings_outside_the_planned_date_window_are_dropped():
    now = datetime.now(UTC)
    old = JobPosting(
        source="x",
        title="Data Analyst",
        posted_at=(now - timedelta(days=90)).isoformat(),
    )
    new = JobPosting(
        source="x",
        title="Data Analyst",
        posted_at=(now - timedelta(days=5)).isoformat(),
    )
    undated = JobPosting(source="x", title="Data Analyst")

    assert not graph._within_date_range(old, 30, now=now)
    assert graph._within_date_range(new, 30, now=now)
    assert graph._within_date_range(undated, 30, now=now)
