"""The model-facing jobs tool.

The model decides what to search for; this tool performs the real fetch
across Adzuna, Himalayas and Jobicy and returns normalized, deduplicated
postings as JSON. Source failures are reported in the payload instead of
raised, so a rate-limited source never aborts an agent run.
"""

import json

from langchain_core.tools import tool

from talent_scout_agent.sources import JobsClient


@tool
def search_jobs(query: str, location: str, max_results: int = 40) -> str:
    """Search real job postings for a role in a location.

    Args:
        query: Role or title to search for, e.g. "Data Analyst" or
            "Backend Engineer".
        location: Hiring location, e.g. "Bangalore, India" or "Texas, USA".
            Use an empty string for remote-only searches.
        max_results: Maximum postings to return across all sources.

    Returns JSON with "postings" (normalized postings: title, employer,
    location, posted_at, salary_min/max, currency, period, description),
    "sources" (per-source counts and errors) and "errors" (human-readable
    source failures). An empty "postings" list with errors means the
    sources were unreachable, not that no jobs exist.
    """
    try:
        with JobsClient() as client:
            result = client.search(
                [query], location, max_results=max(max_results, 1)
            )
    except Exception as exc:  # noqa: BLE001 - the tool must always answer
        return json.dumps(
            {
                "postings": [],
                "sources": [],
                "errors": [f"search failed: {type(exc).__name__}: {exc}"],
            }
        )
    return json.dumps(result.model_dump(), ensure_ascii=False, default=str)
