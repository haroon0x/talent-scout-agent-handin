"""The LangGraph state machine.

Routing is explicit: two conditional edges, exactly the brief's two decisions.
The model judges clarity, writes the plan, calls the search tool, and writes
the brief; Python routes on counts, computes every number, and assembles the
final brief from grounded facts.
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel

from talent_scout_agent import prompts
from talent_scout_agent.analysis import (
    batch_postings,
    build_facts,
)
from talent_scout_agent.llm import get_chat_model
from talent_scout_agent.models import (
    Brief,
    BriefDraft,
    BroadenRequest,
    ClarityVerdict,
    JobPosting,
    Recommendations,
    RunNotes,
    SearchPlan,
    SkillBatch,
    WebPostingBatch,
)
from talent_scout_agent.render import render_brief_markdown
from talent_scout_agent.sources import (  # noqa: F401
    canonical_period,
    dedupe,
    is_relevant,
    location_eligible,
)
from talent_scout_agent.state import TalentScoutState
from talent_scout_agent.tools.jobs import search_jobs
from talent_scout_agent.tools.web import read_page, web_search
from talent_scout_agent.web import search_available

load_dotenv()
DEFAULT_MIN_POSTINGS = int(os.getenv("MIN_RELEVANT_POSTINGS") or 30)
DEFAULT_TOOL_CALL_CAP = int(os.getenv("TOOL_CALL_CAP") or 8)
MAX_RETRIES = 2
MAX_SKILLS_PER_POSTING = 10

BROAD_ROLES = {
    "engineer",
    "analyst",
    "developer",
    "manager",
    "consultant",
    "designer",
    "scientist",
    "architect",
}
BROAD_PLACES = {
    "texas",
    "california",
    "india",
    "usa",
    "united states",
    "uk",
    "canada",
    "australia",
    "germany",
}
VAGUE_ANSWERS = {"", "any", "anything", "not sure", "no idea", "idk", "n/a", "none", "maybe"}


# ---------------------------------------------------------------------------
# small helpers


def _request_text(state: TalentScoutState) -> str:
    lines = [f"Role: {state.get('role', '')}", f"Location: {state.get('location', '')}"]
    if state.get("details"):
        lines.append(f"Details: {state['details']}")
    answers = state.get("clarifying_answers") or {}
    if answers:
        lines.append("Clarifying answers:")
        lines.extend(f"- {question}: {answer}" for question, answer in answers.items())
    return "\n".join(lines)


def _structured(model: Any, schema: type[BaseModel]) -> Any:
    return model.with_structured_output(schema, method="json_schema")


def _fallback_plan(state: TalentScoutState, min_postings: int) -> SearchPlan:
    role = (state.get("role") or "").strip() or "role"
    location = (state.get("location") or "").strip()
    return SearchPlan(
        titles=[role], location=location, date_range_days=30, target_count=min_postings
    )


def _fallback_clarity(state: TalentScoutState) -> ClarityVerdict:
    role = (state.get("role") or "").strip().lower()
    location = (state.get("location") or "").strip()
    details = (state.get("details") or "").strip().lower()
    questions: list[str] = []
    if not location:
        questions.append("Where should I search for this role?")
    if role in BROAD_ROLES and not details:
        questions.append(f"Which discipline of {role} is this?")
    if location.lower() in BROAD_PLACES and (role in BROAD_ROLES or not details):
        questions.append(f"Is {location} the whole region, or one city?")
    return ClarityVerdict(needs_clarification=bool(questions), questions=questions[:3])


def _skills_in_text(skill: str, text: str) -> bool:
    if not skill or not text:
        return False
    pattern = rf"(?<!\w){re.escape(skill.strip())}(?!\w)"
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def _format_salary_band(facts: dict) -> str:
    salary = facts.get("salary") or {}
    median = salary.get("median")
    if median is None:
        return "Not enough disclosed salary data to set a band"
    currency = salary.get("currency") or ""
    p25, p75 = salary.get("p25"), salary.get("p75")
    if p25 is None or p75 is None:
        return f"{currency} {median:,.0f} per year (median of {salary.get('disclosed', 0)})".strip()
    return (
        f"{currency} {p25:,.0f}–{p75:,.0f} per year "
        f"(median {median:,.0f}; {salary.get('disclosed', 0)} postings)"
    ).strip()


def _facts_for_model(facts: dict) -> dict:
    payload = dict(facts)
    payload["salary_display"] = _format_salary_band(facts)
    return payload


def _numbers_in(text: str) -> list[float]:
    values: list[float] = []
    for token in re.findall(r"\d[\d,.]*", text or ""):
        cleaned = token.replace(",", "").rstrip(".")
        try:
            values.append(float(cleaned))
        except ValueError:
            continue
    return values


def _collect_fact_numbers(value: Any, out: set[float]) -> None:
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        out.add(float(value))
        if isinstance(value, float):
            out.add(float(round(value)))
        return
    if isinstance(value, dict):
        for item in value.values():
            _collect_fact_numbers(item, out)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _collect_fact_numbers(item, out)


def _allowed_fact_numbers(facts: dict) -> set[float]:
    """Every number the model may cite, plus current dates and percentages."""
    numbers: set[float] = set()
    _collect_fact_numbers(facts, numbers)
    salary = facts.get("salary") or {}
    share = salary.get("share")
    if isinstance(share, (int, float)):
        numbers.add(float(round(float(share) * 100)))
        numbers.add(float(round(float(share) * 100, 1)))
    year = datetime.now(UTC).year
    numbers.update({float(year - 1), float(year), float(year + 1)})
    return numbers


def _fact_counts(facts: dict) -> set[int]:
    """Counts a posting-backed insight may legitimately use as evidence."""
    counts = {0, 1}
    for key in ("relevant_postings", "distinct_employers", "dated_postings", "recent_30d"):
        value = facts.get(key)
        if isinstance(value, (int, float)):
            counts.add(int(value))
    salary = facts.get("salary") or {}
    for key in ("disclosed", "missing", "excluded_currency", "assumed_year_period"):
        value = salary.get(key)
        if isinstance(value, (int, float)):
            counts.add(int(value))
    for key in ("top_employers", "skills"):
        for item in facts.get(key) or []:
            if isinstance(item, dict) and isinstance(item.get("count"), (int, float)):
                counts.add(int(item["count"]))
    return counts


def _number_matches(value: float, allowed: set[float]) -> bool:
    for candidate in allowed:
        tolerance = 0.01 if abs(candidate) < 10 else 1.0
        if abs(value - candidate) < tolerance:
            return True
    return False


def _narrative_number_errors(
    text: str, label: str, allowed: set[float]
) -> list[str]:
    errors: list[str] = []
    for value in _numbers_in(text):
        if not _number_matches(value, allowed):
            errors.append(
                f"{label} cites {value:,.0f}, which is not in the computed facts"
            )
    return errors


def _brief_validation_errors(
    draft: BriefDraft, facts: dict, research_urls: set[str] | None = None
) -> list[str]:
    """Problems Python must catch without rewriting the model's judgement."""
    errors: list[str] = []
    max_postings = int(facts.get("relevant_postings") or 0)
    allowed_numbers = _allowed_fact_numbers(facts)
    allowed_counts = _fact_counts(facts)
    if not draft.summary.strip():
        errors.append("summary must not be empty")
    else:
        errors.extend(
            _narrative_number_errors(draft.summary, "summary", allowed_numbers)
        )
    if not 3 <= len(draft.insights) <= 6:
        errors.append("insights must contain 3 to 6 findings")
    for index, insight in enumerate(draft.insights, start=1):
        if not insight.text.strip():
            errors.append(f"insight {index}: text is empty")
        else:
            errors.extend(
                _narrative_number_errors(
                    insight.text, f"insight {index}", allowed_numbers
                )
            )
        if not 0 <= insight.evidence_count <= max_postings:
            errors.append(
                f"insight {index}: evidence_count {insight.evidence_count} "
                f"is outside 0..{max_postings}"
            )
        elif insight.evidence_count not in allowed_counts:
            errors.append(
                f"insight {index}: evidence_count {insight.evidence_count} "
                "is not one of the counts in the computed facts"
            )
    errors.extend(
        _narrative_number_errors(
            draft.outlook_reason, "outlook_reason", allowed_numbers
        )
    )

    salary = facts.get("salary") or {}
    if salary.get("median") is not None:
        required = [float(salary["p25"]), float(salary["p75"])] if salary.get("p25") is not None and salary.get("p75") is not None else [float(salary["median"])]
        present = _numbers_in(draft.recommendations.salary_band)
        for value in required:
            if not any(abs(token - value) < 1 for token in present):
                errors.append(
                    "recommendations.salary_band must contain the computed "
                    f"value {value:,.0f}"
                )
                break
    elif "not enough" not in draft.recommendations.salary_band.lower():
        errors.append(
            'recommendations.salary_band must say "Not enough" when no salary '
            "data was computed"
        )

    fact_skills = {item["skill"].casefold() for item in facts.get("skills") or []}
    if len(draft.recommendations.top_skills) > 5:
        errors.append("recommendations.top_skills must contain at most 5 skills")
    for skill in draft.recommendations.top_skills:
        if skill.casefold() not in fact_skills:
            errors.append(
                f"recommendations.top_skills contains {skill!r}, which is not "
                "in the computed skills"
            )

    allowed_urls = {
        url.rstrip("/") for url in (research_urls or set()) if isinstance(url, str)
    }
    if not allowed_urls:
        if draft.market_context:
            errors.append("market_context must be empty when no research was supplied")
    else:
        for item in draft.market_context:
            for url in item.sources:
                if url.rstrip("/") not in allowed_urls:
                    errors.append(
                        f"market_context cites {url!r}, which was not in the "
                        "supplied research"
                    )
    return errors


def _fallback_brief(
    state: TalentScoutState, facts: dict, reason: str
) -> BriefDraft:
    """Facts-only brief used when the model cannot produce a valid draft."""
    plan = state.get("search_plan") or {}
    top_skills = [item["skill"] for item in (facts.get("skills") or [])[:5]]
    return BriefDraft(
        summary=(
            f"{facts.get('relevant_postings', 0)} relevant postings were analysed "
            f"for {state.get('role')} in {state.get('location')}. "
            "The model could not write the narrative this run, so this brief "
            "reports only the computed facts."
        ),
        insights=[],
        recommendations=Recommendations(
            suggested_title=(plan.get("titles") or [state.get("role") or "Role"])[0],
            salary_band=_format_salary_band(facts),
            top_skills=top_skills,
        ),
        hiring_outlook="Competitive",
        outlook_reason="Computed from the fact sheet; the narrative call failed.",
        assumptions=[reason],
    )


# ---------------------------------------------------------------------------
# nodes


def intake(state: TalentScoutState) -> dict:
    return {
        "role": (state.get("role") or "").strip(),
        "location": (state.get("location") or "").strip(),
        "details": (state.get("details") or "").strip(),
        "min_postings": int(state.get("min_postings") or 0),
        "tool_call_cap": int(state.get("tool_call_cap") or 0),
        "postings": [],
        "source_reports": [],
        "tool_calls": [],
        "tool_errors": [],
        "clarifying_answers": {},
        "retry_count": 0,
        "assumptions": [],
        "run_status": "running",
        "run_error": None,
    }


def assess_clarity(state: TalentScoutState, model: Any) -> dict:
    try:
        verdict = _structured(model, ClarityVerdict).invoke(
            [
                SystemMessage(content=prompts.CLARITY),
                HumanMessage(content=_request_text(state)),
            ]
        )
        questions = [question.strip() for question in verdict.questions if question.strip()][:3]
        needs = bool(verdict.needs_clarification and questions)
    except Exception:  # noqa: BLE001 - a rules fallback keeps the graph moving
        verdict = _fallback_clarity(state)
        questions = verdict.questions
        needs = verdict.needs_clarification
    return {"clarity": {"needs_clarification": needs, "questions": questions}}


def route_after_clarity(state: TalentScoutState) -> str:
    return "clarify" if (state.get("clarity") or {}).get("needs_clarification") else "plan"


def clarify(state: TalentScoutState) -> dict:
    questions = (state.get("clarity") or {}).get("questions") or []
    answers = interrupt({"questions": questions})
    if not isinstance(answers, dict):
        answers = {questions[0] if questions else "answer": str(answers)}
    cleaned = {str(key): str(value) for key, value in answers.items()}
    assumptions: list[str] = []
    if cleaned and all(
        (value or "").strip().lower() in VAGUE_ANSWERS for value in cleaned.values()
    ):
        assumptions.append(
            "The user was unsure about the clarifying questions; searched broadly "
            "with the original request."
        )
    return {"clarifying_answers": cleaned, "assumptions": list(state.get("assumptions") or []) + assumptions}


def plan_search(state: TalentScoutState, model: Any, min_postings: int) -> dict:
    try:
        plan = _structured(model, SearchPlan).invoke(
            [
                SystemMessage(content=prompts.PLAN),
                HumanMessage(content=_request_text(state)),
            ]
        )
        titles = [title.strip() for title in plan.titles if title.strip()]
        if not titles:
            raise ValueError("plan had no titles")
        plan.titles = list(dict.fromkeys(titles))[:4]
        plan.location = plan.location.strip() or state.get("location", "")
        plan.date_range_days = plan.date_range_days or 30
        plan.target_count = min_postings
        plan.broaden_level = 0
    except Exception:  # noqa: BLE001 - deterministic fallback
        plan = _fallback_plan(state, min_postings)
    return {"search_plan": plan.model_dump()}


MAX_WEB_PAGES = 3
MODEL_PREVIEW_CHARS = 400
MODEL_TITLE_PREVIEW = 20


def _within_date_range(
    posting: JobPosting,
    days: int,
    *,
    now: datetime | None = None,
) -> bool:
    """Keep undated postings, drop dated ones older than the plan's window."""
    if days <= 0 or not posting.posted_at:
        return True
    try:
        parsed = datetime.fromisoformat(posting.posted_at.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    return parsed >= cutoff


def _tool_result_for_model(name: str, payload: dict) -> str:
    """Summarize a tool result for the model's context.

    The full payload stays in Python: postings keep their descriptions for
    skill extraction, and pages keep their text for the later extraction call.
    Sending all of that back through the model makes each later call slow and
    costly, so the model sees counts, titles and a short preview instead.
    """
    if name == "search_jobs":
        postings = [
            item
            for item in payload.get("postings") or []
            if isinstance(item, dict)
        ]
        summary = {
            "postings_returned": len(postings),
            "titles": [
                {
                    "title": item.get("title"),
                    "employer": item.get("employer"),
                    "location": item.get("location"),
                }
                for item in postings[:MODEL_TITLE_PREVIEW]
            ],
            "sources": payload.get("sources") or [],
            "errors": payload.get("errors") or [],
        }
        return json.dumps(summary, ensure_ascii=False)
    if name == "read_page":
        text = str(payload.get("text") or "")
        return json.dumps(
            {
                "url": payload.get("url"),
                "title": payload.get("title") or "",
                "provider": payload.get("provider"),
                "chars_read": len(text),
                "preview": text[:MODEL_PREVIEW_CHARS],
                "error": payload.get("error"),
            },
            ensure_ascii=False,
        )
    return json.dumps(payload, ensure_ascii=False)


def _extract_web_postings(
    pages: list[dict], model: Any
) -> tuple[list[JobPosting], list[str]]:
    """Turn pages the model read into postings, one extraction call per page."""
    assumptions: list[str] = []
    postings: list[JobPosting] = []
    for page in pages[:MAX_WEB_PAGES]:
        url = str(page.get("url") or "")
        text = str(page.get("text") or "")
        if not url or not text:
            continue
        try:
            batch = _structured(model, WebPostingBatch).invoke(
                [
                    SystemMessage(content=prompts.EXTRACT_WEB_POSTINGS),
                    HumanMessage(
                        content=json.dumps(
                            {
                                "url": url,
                                "title": page.get("title") or "",
                                "text": f"<page>\n{text[:6000]}\n</page>",
                            },
                            ensure_ascii=False,
                        )
                    ),
                ]
            )
        except Exception as exc:  # noqa: BLE001 - one bad page must not stop the fetch
            assumptions.append(
                f"Web posting extraction failed for {url}: {type(exc).__name__}."
            )
            continue
        for item in batch.postings:
            if (item.source_url or "").rstrip("/") != url.rstrip("/"):
                assumptions.append(
                    f"Ignored a web posting whose source URL did not match {url}."
                )
                continue
            title = item.title.strip()
            if not title:
                continue
            postings.append(
                JobPosting(
                    source=f"web:{page.get('provider') or 'web'}",
                    source_id=f"{url}#{title[:80]}",
                    title=title,
                    employer=item.employer,
                    location=item.location,
                    description=(item.description or "")[:2000],
                    posted_at=item.posted_at,
                    salary_min=item.salary_min,
                    salary_max=item.salary_max,
                    currency=item.currency,
                    period=canonical_period(item.period),
                )
            )
    return postings, assumptions


def fetch_postings(state: TalentScoutState, model: Any, tool_call_cap: int) -> dict:
    plan = state.get("search_plan") or {}
    previous = [
        call.get("args")
        for call in state.get("tool_calls") or []
        if isinstance(call, dict)
    ]
    context = {
        "plan": plan,
        "already_searched": previous,
        "tool_call_cap": tool_call_cap,
    }
    messages: list[Any] = [
        SystemMessage(content=prompts.FETCH),
        HumanMessage(content=json.dumps(context, ensure_ascii=False)),
    ]
    bound = model.bind_tools(
        [search_jobs, web_search, read_page], tool_choice="auto"
    )
    tools = {"search_jobs": search_jobs, "web_search": web_search, "read_page": read_page}

    postings: list[JobPosting] = []
    for item in state.get("postings") or []:
        try:
            postings.append(JobPosting(**item))
        except Exception:  # noqa: BLE001 - an old checkpoint may not fit
            continue
    reports: list[dict] = list(state.get("source_reports") or [])
    calls: list[dict] = []
    errors: list[str] = []
    web_pages: list[dict] = []

    for _ in range(tool_call_cap):
        reply = bound.invoke(messages)
        messages.append(reply)
        tool_calls = getattr(reply, "tool_calls", None) or []
        if not tool_calls:
            break
        for call in tool_calls:
            if len(calls) >= tool_call_cap:
                break
            name = call.get("name") or ""
            args = call.get("args") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            calls.append({"tool": name, "args": args})
            tool = tools.get(name)
            if tool is None:
                errors.append(f"unknown tool {name!r}")
                messages.append(
                    ToolMessage(
                        content=json.dumps({"errors": [f"unknown tool {name!r}"]}),
                        tool_call_id=call.get("id") or "call",
                    )
                )
                continue
            try:
                raw = tool.invoke(args)
            except Exception as exc:  # noqa: BLE001 - report tool failure to the model
                raw = json.dumps({"postings": [], "sources": [], "errors": [str(exc)]})
            try:
                payload = json.loads(raw)
            except ValueError:
                errors.append("tool returned invalid JSON")
                messages.append(
                    ToolMessage(content=raw, tool_call_id=call.get("id") or "call")
                )
                continue
            messages.append(
                ToolMessage(
                    content=_tool_result_for_model(name, payload),
                    tool_call_id=call.get("id") or "call",
                )
            )
            if name == "search_jobs":
                for item in payload.get("postings") or []:
                    try:
                        postings.append(JobPosting(**item))
                    except Exception:  # noqa: BLE001 - skip a malformed posting
                        continue
                reports.extend(payload.get("sources") or [])
                errors.extend(payload.get("errors") or [])
            elif name == "web_search":
                errors.extend(payload.get("errors") or [])
            elif name == "read_page":
                if payload.get("error"):
                    errors.append(f"read {args.get('url')}: {payload['error']}")
                elif payload.get("text"):
                    url = str(payload.get("url") or args.get("url") or "")
                    if url and all(page["url"] != url for page in web_pages):
                        web_pages.append(
                            {
                                "url": url,
                                "title": payload.get("title") or "",
                                "text": payload.get("text") or "",
                                "provider": payload.get("provider"),
                            }
                        )
        if len(calls) >= tool_call_cap:
            break

    web_postings, web_assumptions = _extract_web_postings(web_pages, model)
    if web_postings:
        titles = plan.get("titles") or []
        wanted_location = plan.get("location") or state.get("location") or ""
        kept_web = [
            posting
            for posting in web_postings
            if is_relevant(posting, titles)
            and location_eligible(posting.location, wanted_location)
        ]
        if len(kept_web) != len(web_postings):
            web_assumptions.append(
                f"Dropped {len(web_postings) - len(kept_web)} web posting"
                f"{'' if len(web_postings) - len(kept_web) == 1 else 's'} "
                "that did not match the planned title or market."
            )
        postings.extend(kept_web)
        reports.append(
            {
                "source": "web",
                "fetched": len(web_pages),
                "kept": len(kept_web),
                "error": None,
            }
        )

    date_range = int(plan.get("date_range_days") or 0)
    if date_range > 0:
        kept_by_date = [
            posting for posting in postings
            if _within_date_range(posting, date_range)
        ]
        if len(kept_by_date) != len(postings):
            web_assumptions.append(
                f"Dropped {len(postings) - len(kept_by_date)} posting"
                f"{'' if len(postings) - len(kept_by_date) == 1 else 's'} "
                f"older than the planned {date_range}-day window."
            )
        postings = kept_by_date

    unique = dedupe(postings)
    return {
        "postings": [posting.model_dump() for posting in unique],
        "source_reports": reports,
        "tool_calls": (state.get("tool_calls") or []) + calls,
        "tool_errors": list(
            dict.fromkeys((state.get("tool_errors") or []) + errors)
        ),
        "assumptions": list(state.get("assumptions") or []) + web_assumptions,
    }


def route_after_fetch(state: TalentScoutState, min_postings: int) -> str:
    count = len(state.get("postings") or [])
    retries = int(state.get("retry_count") or 0)
    if count >= min_postings or retries >= MAX_RETRIES:
        return "analyze"
    return "broaden"


def broaden_search(state: TalentScoutState, model: Any) -> dict:
    plan = dict(state.get("search_plan") or {})
    postings = len(state.get("postings") or [])
    previous = [call.get("args") for call in state.get("tool_calls") or []]
    request = (
        f"{_request_text(state)}\n\n"
        f"Current plan: {json.dumps(plan, ensure_ascii=False)}\n"
        f"Relevant postings found so far: {postings}\n"
        f"Previous searches: {json.dumps(previous, ensure_ascii=False)}"
    )
    try:
        wider = _structured(model, BroadenRequest).invoke(
            [SystemMessage(content=prompts.BROADEN), HumanMessage(content=request)]
        )
        titles = [title.strip() for title in wider.titles if title.strip()]
        if not titles:
            raise ValueError("no broader titles")
        plan["titles"] = list(dict.fromkeys(titles))[:4]
        plan["date_range_days"] = wider.date_range_days or (plan.get("date_range_days") or 30) * 2
        reason = wider.reason
    except Exception:  # noqa: BLE001 - widen deterministically
        plan["date_range_days"] = (plan.get("date_range_days") or 30) * 2
        reason = "Widened the date range after a thin result set."
    plan["broaden_level"] = int(plan.get("broaden_level") or 0) + 1
    retries = int(state.get("retry_count") or 0) + 1
    return {
        "search_plan": plan,
        "retry_count": retries,
        "assumptions": list(state.get("assumptions") or [])
        + [f"Search broadened ({retries}/{MAX_RETRIES}): {reason}"],
    }


def _extract_skills(
    postings: list[JobPosting], model: Any
) -> tuple[list[JobPosting], list[str], int]:
    """Per-batch structured extraction; returns postings, assumptions, batch count."""
    assumptions: list[str] = []
    batches = batch_postings(postings)
    for index, batch in enumerate(batches, start=1):
        payload = [
            {
                "id": f"p{postings.index(posting)}",
                "title": posting.title,
                "employer": posting.employer,
                "description": (posting.description or "")[:1500],
            }
            for posting in batch
        ]
        try:
            result = _structured(model, SkillBatch).invoke(
                [
                    SystemMessage(content=prompts.SKILLS),
                    HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
                ]
            )
        except Exception as exc:  # noqa: BLE001 - one bad batch must not stop the run
            assumptions.append(f"Skill extraction failed for batch {index}: {exc}")
            continue
        by_id = {item.posting_id: item.skills for item in result.postings}
        for posting in batch:
            raw_skills = by_id.get(f"p{postings.index(posting)}") or []
            haystack = f"{posting.title} {posting.description or ''}"
            kept: list[str] = []
            for skill in raw_skills:
                cleaned = " ".join(str(skill).strip().split())
                if cleaned and _skills_in_text(cleaned, haystack):
                    kept.append(cleaned)
            posting.skills = list(dict.fromkeys(kept))[:MAX_SKILLS_PER_POSTING]
    return postings, assumptions, len(batches)


def analyze_market(state: TalentScoutState, model: Any, min_postings: int) -> dict:
    postings = [JobPosting(**item) for item in state.get("postings") or []]
    assumptions: list[str] = list(state.get("assumptions") or [])
    batches = 0
    if postings:
        postings, skill_assumptions, batches = _extract_skills(postings, model)
        assumptions.extend(skill_assumptions)
    facts = build_facts(postings, state.get("location"), min_postings=min_postings)
    facts["skill_batches"] = batches
    return {
        "postings": [posting.model_dump() for posting in postings],
        "analysis": facts,
        "assumptions": assumptions,
    }


def research_market(state: TalentScoutState, model: Any, tool_call_cap: int = 3) -> dict:
    """Read external context for the brief; never counted as posting evidence."""
    assumptions = list(state.get("assumptions") or [])
    if not search_available():
        assumptions.append(
            "Web research skipped: no search provider key is configured."
        )
        return {
            "research_pages": [],
            "research_queries": [],
            "assumptions": assumptions,
        }

    facts = state.get("analysis") or {}
    context = {
        "request": _request_text(state),
        "postings_found": facts.get("relevant_postings"),
        "salary_disclosed": (facts.get("salary") or {}).get("disclosed"),
        "tool_call_cap": tool_call_cap,
    }
    messages: list[Any] = [
        SystemMessage(content=prompts.RESEARCH),
        HumanMessage(content=json.dumps(context, ensure_ascii=False)),
    ]
    bound = model.bind_tools([web_search, read_page], tool_choice="auto")
    tools = {"web_search": web_search, "read_page": read_page}
    pages: list[dict] = []
    queries: list[dict] = []
    errors: list[str] = []

    for _ in range(tool_call_cap):
        reply = bound.invoke(messages)
        messages.append(reply)
        tool_calls = getattr(reply, "tool_calls", None) or []
        if not tool_calls:
            break
        for call in tool_calls:
            if len(queries) >= tool_call_cap:
                break
            name = call.get("name") or ""
            args = call.get("args") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            queries.append({"tool": name, "args": args})
            tool = tools.get(name)
            if tool is None:
                errors.append(f"unknown research tool {name!r}")
                continue
            try:
                raw = tool.invoke(args)
            except Exception as exc:  # noqa: BLE001 - research must not abort the run
                errors.append(f"{name}: {exc}")
                continue
            try:
                payload = json.loads(raw)
            except ValueError:
                errors.append(f"{name}: invalid JSON")
                messages.append(
                    ToolMessage(content=raw, tool_call_id=call.get("id") or "call")
                )
                continue
            messages.append(
                ToolMessage(
                    content=_tool_result_for_model(name, payload),
                    tool_call_id=call.get("id") or "call",
                )
            )
            if name == "web_search":
                errors.extend(payload.get("errors") or [])
            elif name == "read_page":
                if payload.get("error"):
                    errors.append(
                        f"read {args.get('url')}: {payload['error']}"
                    )
                elif payload.get("text"):
                    url = str(payload.get("url") or args.get("url") or "")
                    if url and all(page["url"] != url for page in pages):
                        pages.append(
                            {
                                "url": url,
                                "title": payload.get("title") or "",
                                "text": payload.get("text") or "",
                                "provider": payload.get("provider"),
                            }
                        )
        if len(queries) >= tool_call_cap:
            break

    if errors:
        assumptions.append("Research issues: " + "; ".join(errors[:3]))
    if queries and not pages:
        assumptions.append(
            "Web research ran but no page could be read; the brief has no "
            "external context."
        )
    return {
        "research_pages": pages[:3],
        "research_queries": queries,
        "assumptions": assumptions,
    }


def write_brief(state: TalentScoutState, model: Any) -> dict:
    facts = state.get("analysis") or {}
    plan = state.get("search_plan") or {}
    answers = state.get("clarifying_answers") or {}
    assumptions = list(state.get("assumptions") or [])

    salary = facts.get("salary") or {}
    if salary.get("excluded_currency"):
        assumptions.append(
            f"{salary['excluded_currency']} postings were excluded from salary stats "
            f"because they were not in {salary.get('currency')} or had no currency."
        )
    if salary.get("assumed_year_period"):
        assumptions.append(
            f"{salary['assumed_year_period']} postings without a pay period were treated as annual."
        )
    if int(facts.get("relevant_postings") or 0) < 5:
        assumptions.append("Very few postings matched; treat every finding as directional.")
    reports = state.get("source_reports") or []
    failed = sorted({r.get("source") for r in reports if r.get("error")})
    if "adzuna" in failed or not any(r.get("source") == "adzuna" for r in reports):
        assumptions.append(
            "Adzuna was unavailable or unconfigured, so on-site coverage may be missing; "
            "the keyless sources (Himalayas, Jobicy) are remote-only."
        )
    if reports:
        assumptions.append(
            "Sources used: "
            + ", ".join(f"{r.get('source')} ({r.get('kept', 0)} kept)" for r in reports)
            + "."
        )

    research_pages = state.get("research_pages") or []
    research_urls = {
        str(page.get("url")) for page in research_pages if page.get("url")
    }
    research_block = ""
    if research_pages:
        research_block = (
            "\n\nExternal research (context only; never count these as postings):\n"
            + json.dumps(
                [
                    {
                        "title": page.get("title"),
                        "url": page.get("url"),
                        "text": (page.get("text") or "")[:4000],
                    }
                    for page in research_pages[:3]
                ],
                ensure_ascii=False,
            )
        )

    facts_payload = _facts_for_model(facts)
    messages: list[Any] = [
        SystemMessage(content=prompts.BRIEF),
        HumanMessage(
            content=(
                f"{_request_text(state)}\n\n"
                f"Search plan: {json.dumps(plan, ensure_ascii=False)}\n\n"
                f"Facts (only these numbers may appear):\n"
                f"{json.dumps(facts_payload, ensure_ascii=False)}"
                f"{research_block}"
            )
        ),
    ]

    draft: BriefDraft | None = None
    errors: list[str]
    try:
        draft = _structured(model, BriefDraft).invoke(messages)
        errors = _brief_validation_errors(draft, facts, research_urls)
        if errors:
            messages = messages + [
                AIMessage(content=draft.model_dump_json()),
                HumanMessage(
                    content=(
                        "Your previous draft is invalid:\n- "
                        + "\n- ".join(errors)
                        + "\n\nRewrite the full brief JSON and fix only these "
                        "problems. Do not change any number that is not listed."
                    )
                ),
            ]
            draft = _structured(model, BriefDraft).invoke(messages)
            errors = _brief_validation_errors(draft, facts, research_urls)
    except Exception as exc:  # noqa: BLE001 - facts-only fallback
        draft = _fallback_brief(
            state, facts, f"The narrative model call failed: {type(exc).__name__}."
        )
        errors = []

    if draft is None or errors:
        reason = "The model draft failed validation; the brief reports computed facts only."
        if errors:
            reason += " " + "; ".join(errors[:3])
        draft = _fallback_brief(state, facts, reason)

    brief = Brief(
        summary=draft.summary.strip(),
        insights=draft.insights,
        recommendations=draft.recommendations,
        hiring_outlook=draft.hiring_outlook,
        outlook_reason=draft.outlook_reason.strip(),
        market_context=draft.market_context,
        run_notes=RunNotes(
            questions_asked=(state.get("clarity") or {}).get("questions") or [],
            answers_given=[f"{q}: {a}" for q, a in answers.items()],
            postings_analysed=len(state.get("postings") or []),
            assumptions=list(dict.fromkeys(assumptions + draft.assumptions)),
            retries=int(state.get("retry_count") or 0),
        ),
    )
    return {
        "brief": brief.model_dump(),
        "brief_markdown": render_brief_markdown(
            brief,
            role=str(state.get("role") or ""),
            location=str(state.get("location") or ""),
        ),
    }


# ---------------------------------------------------------------------------
# graph


def build_graph(
    *,
    model: Any = None,
    checkpointer: Any = None,
    min_postings: int | None = None,
    tool_call_cap: int | None = None,
):
    """Compile the graph. Tests inject a scripted model and a MemorySaver."""
    model = model or get_chat_model()
    min_postings = DEFAULT_MIN_POSTINGS if min_postings is None else min_postings
    tool_call_cap = DEFAULT_TOOL_CALL_CAP if tool_call_cap is None else tool_call_cap

    graph = StateGraph(TalentScoutState)
    graph.add_node("intake", intake)
    graph.add_node("assess_clarity", lambda state: assess_clarity(state, model))
    graph.add_node("clarify", clarify)
    graph.add_node("plan", lambda state: plan_search(state, model, min_postings))
    graph.add_node("fetch", lambda state: fetch_postings(state, model, tool_call_cap))
    graph.add_node("broaden", lambda state: broaden_search(state, model))
    graph.add_node("analyze", lambda state: analyze_market(state, model, min_postings))
    graph.add_node("research", lambda state: research_market(state, model))
    graph.add_node("brief", lambda state: write_brief(state, model))

    graph.add_edge(START, "intake")
    graph.add_edge("intake", "assess_clarity")
    graph.add_conditional_edges(
        "assess_clarity", route_after_clarity, {"clarify": "clarify", "plan": "plan"}
    )
    graph.add_edge("clarify", "plan")
    graph.add_edge("plan", "fetch")
    graph.add_conditional_edges(
        "fetch",
        lambda state: route_after_fetch(state, min_postings),
        {"analyze": "analyze", "broaden": "broaden"},
    )
    graph.add_edge("broaden", "fetch")
    graph.add_edge("analyze", "research")
    graph.add_edge("research", "brief")
    graph.add_edge("brief", END)

    return graph.compile(checkpointer=checkpointer or MemorySaver())
