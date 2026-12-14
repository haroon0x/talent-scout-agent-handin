"""Typed graph state.

Every field here is part of the checkpointed state. LangGraph drops node
updates for keys that are not declared, so new state must be added here first.
"""

from typing import Any, TypedDict


class TalentScoutState(TypedDict, total=False):
    # Intake (Step 1)
    role: str
    location: str
    details: str  # optional: seniority, remote/on-site, currency, free text
    min_postings: int  # the target this run was started with
    tool_call_cap: int  # the loop guard this run was started with

    # Clarify (Step 2)
    clarity: dict[str, Any]  # the model's clarity verdict and questions
    needs_clarification: bool
    clarifying_questions: list[str]
    clarifying_answers: dict[str, str]

    # Plan and fetch (Step 3)
    search_plan: dict[str, Any]
    postings: list[dict[str, Any]]  # JobPosting.model_dump() entries, deduped
    retry_count: int  # broaden retries used, max 2 per brief
    source_reports: list[dict[str, Any]]  # per-source fetch outcome
    tool_calls: list[dict[str, Any]]  # the calls the model chose, in order
    tool_errors: list[str]  # tool failures the model was told about

    # Analyse and brief (Steps 4-5)
    analysis: dict[str, Any]
    research_pages: list[dict[str, Any]]  # external context read during research
    research_queries: list[dict[str, Any]]
    brief: dict[str, Any]  # Brief.model_dump() once written
    brief_markdown: str  # readable Markdown rendered from the brief

    # Run health, persisted so a later snapshot is not mistaken for running
    run_status: str
    run_error: str | None

    # Provenance for the brief's run notes
    assumptions: list[str]  # data and search assumptions accumulated over the run
    run_notes: dict[str, Any]
