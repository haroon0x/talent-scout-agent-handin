"""The research node, web-page posting extraction and their guardrails."""

import json

from langchain_core.messages import AIMessage

from talent_scout_agent import graph
from talent_scout_agent.models import (
    JobPosting,
    WebPosting,
    WebPostingBatch,
)


class ScriptedToolModel:
    """bind_tools returns self; invoke returns queued replies."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.bound: list = []

    def bind_tools(self, tools, tool_choice=None):
        self.bound.append(tools)
        return self

    def invoke(self, messages):
        return self.replies.pop(0)


class FakeTool:
    def __init__(self, payload: dict):
        self.payload = payload
        self.calls: list[dict] = []

    def invoke(self, args):
        self.calls.append(args)
        return json.dumps(self.payload)


def test_research_skips_when_no_search_key_is_configured(monkeypatch):
    monkeypatch.setattr(graph, "search_available", lambda: False)
    result = graph.research_market(
        {"role": "Data Analyst", "location": "Austin", "analysis": {}},
        ScriptedToolModel(),
    )
    assert result["research_pages"] == []
    assert "no search provider key" in result["assumptions"][-1]


def test_research_reads_one_page_and_keeps_its_url(monkeypatch):
    monkeypatch.setattr(graph, "search_available", lambda: True)
    page_tool = FakeTool(
        {
            "url": "https://example.com/report",
            "provider": "jina",
            "title": "Pay report",
            "text": "Median pay rose 4%.",
            "error": None,
        }
    )
    monkeypatch.setattr(graph, "read_page", page_tool)
    monkeypatch.setattr(graph, "web_search", FakeTool({}))
    model = ScriptedToolModel(
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "read_page",
                    "args": {"url": "https://example.com/report"},
                    "id": "call-1",
                }
            ],
        ),
        AIMessage(content="DONE"),
    )

    result = graph.research_market(
        {"role": "Data Analyst", "location": "Austin", "analysis": {}}, model
    )

    assert page_tool.calls == [{"url": "https://example.com/report"}]
    assert result["research_pages"] == [
        {
            "url": "https://example.com/report",
            "title": "Pay report",
            "text": "Median pay rose 4%.",
            "provider": "jina",
        }
    ]
    assert result["research_queries"][0]["tool"] == "read_page"


def test_web_extraction_drops_posting_whose_source_url_does_not_match():
    class Extractor:
        def with_structured_output(self, schema, method=None):
            assert schema is WebPostingBatch
            return self

        def invoke(self, messages):
            return WebPostingBatch(
                postings=[
                    WebPosting(
                        title="Data Analyst",
                        employer="Acme",
                        source_url="https://example.com/jobs/1",
                    ),
                    WebPosting(
                        title="Data Analyst",
                        employer="Other",
                        source_url="https://evil.example/jobs/1",
                    ),
                ]
            )

    pages = [
        {
            "url": "https://example.com/jobs/1",
            "title": "Data Analyst - Acme",
            "text": "SQL and Python",
            "provider": "jina",
        }
    ]
    postings, assumptions = graph._extract_web_postings(pages, Extractor())

    assert [posting.employer for posting in postings] == ["Acme"]
    assert postings[0].source == "web:jina"
    assert postings[0].source_id.startswith("https://example.com/jobs/1#")
    assert "did not match" in assumptions[0]


def test_web_extraction_marks_postings_for_dedupe_by_url_and_title():
    class Extractor:
        def with_structured_output(self, schema, method=None):
            return self

        def invoke(self, messages):
            return WebPostingBatch(
                postings=[
                    WebPosting(
                        title="Data Analyst",
                        employer="Acme",
                        source_url="https://example.com/jobs/1",
                    )
                ]
            )

    page = {
        "url": "https://example.com/jobs/1",
        "title": "Data Analyst - Acme",
        "text": "SQL",
        "provider": "jina",
    }
    first, _ = graph._extract_web_postings([page], Extractor())
    second, _ = graph._extract_web_postings([page], Extractor())

    deduped = graph.dedupe(first + second)
    assert len(deduped) == 1
    assert isinstance(deduped[0], JobPosting)
