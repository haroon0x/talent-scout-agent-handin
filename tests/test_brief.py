"""The model owns the brief; Python only checks it and renders Markdown."""

from talent_scout_agent.analysis import build_facts
from talent_scout_agent.graph import write_brief
from talent_scout_agent.models import (
    BriefDraft,
    Insight,
    JobPosting,
    MarketContextItem,
    Recommendations,
)
from talent_scout_agent.render import render_brief_markdown

FACTS = {
    "market_currency": "USD",
    "relevant_postings": 20,
    "distinct_employers": 12,
    "top_employers": [{"employer": "Acme", "count": 3}],
    "dated_postings": 18,
    "recent_30d": 15,
    "salary": {
        "currency": "USD",
        "period": "year",
        "median": 100000.0,
        "p25": 80000.0,
        "p75": 120000.0,
        "disclosed": 10,
        "share": 0.5,
        "missing": 10,
        "excluded_currency": 0,
        "assumed_year_period": 0,
    },
    "skills": [
        {"skill": "SQL", "count": 9},
        {"skill": "Python", "count": 7},
        {"skill": "Excel", "count": 5},
    ],
}

GOOD = BriefDraft(
    summary="Twenty relevant postings across twelve employers; pay is advertised in half of them.",
    insights=[
        Insight(text="Demand is steady across the market.", confidence="High", evidence_count=20),
        Insight(text="Half the postings hide pay.", confidence="Medium", evidence_count=10),
        Insight(text="SQL and Python lead the stack.", confidence="High", evidence_count=9),
    ],
    recommendations=Recommendations(
        suggested_title="Data Analyst",
        salary_band="USD 80,000–120,000 per year (median 100,000; 10 postings)",
        top_skills=["SQL", "Python", "Excel"],
    ),
    hiring_outlook="Competitive",
    outlook_reason="Many employers chase the same SQL and Python profile.",
    assumptions=["Confidence: High at 15+ consistent postings; Medium at 8+; Low below that."],
)


class ScriptedModel:
    """with_structured_output returns the queued drafts in order."""

    def __init__(self, *drafts):
        self.drafts = list(drafts)
        self.calls: list[list] = []

    def with_structured_output(self, schema, method=None):
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        draft = self.drafts.pop(0)
        if isinstance(draft, Exception):
            raise draft
        return draft


def state() -> dict:
    return {
        "role": "Data Analyst",
        "location": "Austin, Texas",
        "search_plan": {"titles": ["Data Analyst"], "location": "Austin, Texas"},
        "postings": [{"title": "Data Analyst"} for _ in range(20)],
        "analysis": FACTS,
        "clarity": {"questions": ["Which city?"]},
        "clarifying_answers": {"Which city?": "Austin"},
        "assumptions": ["Remote-only sources cover remote roles only."],
        "retry_count": 1,
        "source_reports": [{"source": "adzuna", "kept": 20, "error": None}],
    }


def test_model_writes_confidence_and_python_keeps_it():
    model = ScriptedModel(GOOD)
    result = write_brief(state(), model)

    brief = result["brief"]
    assert [item["confidence"] for item in brief["insights"]] == ["High", "Medium", "High"]
    assert [item["evidence_count"] for item in brief["insights"]] == [20, 10, 9]
    assert brief["recommendations"]["suggested_title"] == "Data Analyst"
    assert brief["recommendations"]["salary_band"] == GOOD.recommendations.salary_band
    assert result["brief_markdown"].count("## Insights") == 1


def test_run_notes_keep_exact_state_facts():
    result = write_brief(state(), ScriptedModel(GOOD))
    notes = result["brief"]["run_notes"]
    assert notes["questions_asked"] == ["Which city?"]
    assert notes["answers_given"] == ["Which city?: Austin"]
    assert notes["postings_analysed"] == 20
    assert notes["retries"] == 1


def test_invalid_evidence_count_is_sent_back_once():
    bad = GOOD.model_copy(deep=True)
    bad.insights[0].evidence_count = 99
    model = ScriptedModel(bad, GOOD)
    result = write_brief(state(), model)

    assert len(model.calls) == 2
    repair = model.calls[1][-1].content
    assert "evidence_count 99" in repair
    assert result["brief"]["insights"][0]["evidence_count"] == 20


def test_invented_skill_is_rejected_then_python_falls_back():
    bad = GOOD.model_copy(deep=True)
    bad.recommendations.top_skills = ["SQL", "Python", "Rust"]
    model = ScriptedModel(bad, bad)
    result = write_brief(state(), model)

    brief = result["brief"]
    assert brief["insights"] == []
    assert "failed validation" in brief["run_notes"]["assumptions"][-1]
    assert "Rust" in brief["run_notes"]["assumptions"][-1]


def test_model_failure_falls_back_without_inventing_confidence():
    result = write_brief(state(), ScriptedModel(RuntimeError("boom")))
    brief = result["brief"]
    assert brief["insights"] == []
    assert brief["recommendations"]["top_skills"] == ["SQL", "Python", "Excel"]


def test_analysis_facts_have_no_confidence_bands():
    postings = [
        JobPosting(
            source="test",
            title="Data Analyst",
            employer="Acme",
            location="Austin",
            description="SQL and Python",
            salary_min=90000,
            salary_max=110000,
            currency="USD",
            period="year",
            skills=["SQL"],
        )
    ]
    facts = build_facts(postings, "Austin", min_postings=30)
    assert "confidence" not in facts


def test_markdown_renders_each_tag_with_its_count():
    result = write_brief(state(), ScriptedModel(GOOD))
    markdown = result["brief_markdown"]
    assert "**High** · 20 postings" in markdown
    assert "**Medium** · 10 postings" in markdown
    assert "## Recommendations" in markdown
    assert "**Competitive**" in markdown


def test_market_context_requires_supplied_research():
    with_context = GOOD.model_copy(deep=True)
    with_context.market_context = [
        MarketContextItem(text="Pay reports are rising.", sources=["https://example.com/report"])
    ]
    result = write_brief(state(), ScriptedModel(with_context, with_context))
    assert result["brief"]["market_context"] == []
    assert "market_context must be empty" in result["brief"]["run_notes"]["assumptions"][-1]


def test_invented_numbers_in_the_narrative_are_rejected():
    bad = GOOD.model_copy(deep=True)
    bad.summary = "The market has 999,999 postings."
    bad.insights[0].text = "There are 777,777 employers."
    bad.outlook_reason = "Demand is at 555,555."
    model = ScriptedModel(bad, bad)
    result = write_brief(state(), model)

    assumptions = result["brief"]["run_notes"]["assumptions"]
    assert model.calls and len(model.calls) == 2
    assert any("999,999" in item for item in assumptions)
    assert any("777,777" in item for item in assumptions)
    assert any("555,555" in item for item in assumptions)
    assert result["brief"]["insights"] == []


def test_evidence_count_must_match_a_computed_count():
    bad = GOOD.model_copy(deep=True)
    bad.insights[0].evidence_count = 4
    model = ScriptedModel(bad, GOOD)
    result = write_brief(state(), model)

    assert len(model.calls) == 2
    assert "not one of the counts in the computed facts" in model.calls[1][-1].content
    assert result["brief"]["insights"][0]["evidence_count"] == 20


def test_markdown_context_is_labelled_as_not_evidence():
    with_research = state()
    with_research["research_pages"] = [
        {"url": "https://example.com/report", "title": "Report", "text": "Pay is rising."}
    ]
    draft = GOOD.model_copy(deep=True)
    draft.market_context = [
        MarketContextItem(
            text="Pay reports are rising.",
            sources=["https://example.com/report"],
        )
    ]
    result = write_brief(with_research, ScriptedModel(draft))
    assert result["brief"]["market_context"]
    assert "not evidence" in result["brief_markdown"]
