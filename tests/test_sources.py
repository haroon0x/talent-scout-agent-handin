import json

import httpx

from talent_scout_agent.config import Settings
from talent_scout_agent.models import JobPosting
from talent_scout_agent.sources import (
    JobsClient,
    canonical_period,
    dedupe,
    infer_country,
    is_relevant,
    location_eligible,
    strip_html,
)


def _client(handler, settings=None, sleep=None):
    transport = httpx.MockTransport(handler)
    return JobsClient(
        settings or Settings(),
        transport=transport,
        sleep=sleep or (lambda _seconds: None),
        max_attempts=3,
    )


HIMALAYAS_PAYLOAD = {
    "totalCount": 1,
    "jobs": [
        {
            "title": "Data Analyst",
            "companyName": "Acme",
            "guid": "https://himalayas.app/jobs/data-analyst-1",
            "locationRestrictions": ["United States"],
            "description": "<p>Analyse <b>data</b> &amp; ship dashboards.</p>",
            "pubDate": 1797080900,
            "minSalary": 90000,
            "maxSalary": 120000,
            "salaryPeriod": "annual",
            "currency": "USD",
        }
    ],
}

JOBICY_PAYLOAD = {
    "jobCount": 1,
    "jobs": [
        {
            "id": 168646,
            "jobTitle": "Senior Data Analyst",
            "companyName": "Globex",
            "jobGeo": "USA",
            "jobDescription": "<div>SQL and <i>Python</i></div>",
            "pubDate": "2026-12-12T09:31:32+00:00",
            "salaryMin": 250000,
            "salaryMax": 280000,
            "salaryCurrency": "USD",
            "salaryPeriod": "yearly",
        }
    ],
}

ADZUNA_PAYLOAD = {
    "results": [
        {
            "id": "12345",
            "title": "Data Analyst",
            "company": {"display_name": "Initech"},
            "location": {"display_name": "Bangalore, Karnataka"},
            "description": "Look at <strong>data</strong>.",
            "created": "2026-12-01T08:00:00Z",
            "salary_min": 800000,
            "salary_max": 1200000,
        }
    ]
}


def _routes(**payloads):
    """Mock handler keyed by host, recording the requests it saw."""

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "himalayas" in host:
            return httpx.Response(200, json=payloads.get("himalayas", HIMALAYAS_PAYLOAD))
        if "jobicy" in host:
            return httpx.Response(200, json=payloads.get("jobicy", JOBICY_PAYLOAD))
        if "adzuna" in host:
            return httpx.Response(200, json=payloads.get("adzuna", ADZUNA_PAYLOAD))
        return httpx.Response(404)

    return handler


def test_himalayas_normalized_with_salary_and_clean_description():
    with _client(_routes()) as client:
        result = client.search(
            ["Data Analyst"],
            "Austin, Texas",
            max_results=10,
            include_remote_sources=True,
        )
    posting = next(p for p in result.postings if p.source == "himalayas")
    assert posting.source == "himalayas"
    assert posting.title == "Data Analyst"
    assert posting.employer == "Acme"
    assert posting.salary_min == 90000 and posting.salary_max == 120000
    assert posting.currency == "USD" and posting.period == "year"
    assert "<" not in (posting.description or "")
    assert "&" in (posting.description or "")
    assert posting.posted_at is not None and posting.posted_at.endswith("+00:00")


def test_jobicy_normalized_and_geo_uses_country():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        if "jobicy" in request.url.host:
            return httpx.Response(200, json=JOBICY_PAYLOAD)
        return httpx.Response(200, json={"jobs": []})

    with _client(handler) as client:
        result = client.search(["Data Analyst"], "Austin, Texas", max_results=10)

    posting = result.postings[0]
    assert posting.source == "jobicy" and posting.source_id == "168646"
    assert posting.salary_max == 280000 and posting.period == "year"
    assert posting.location == "USA"
    assert any(url.host == "jobicy.com" and url.params.get("geo") == "usa" for url in seen)


def test_adzuna_requires_credentials_and_reports_instead_of_crashing():
    with _client(_routes()) as client:
        result = client.search(["Data Analyst"], "Austin, Texas", max_results=5)
    report = {r.source: r for r in result.reports}
    assert "ADZUNA" in (report["adzuna"].error or "")
    assert result.postings  # the other sources still delivered


def test_adzuna_normalizes_with_inferred_market_and_currency():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        if "adzuna" in request.url.host:
            return httpx.Response(200, json=ADZUNA_PAYLOAD)
        return httpx.Response(200, json={"jobs": []})

    settings = Settings(adzuna_app_id="id", adzuna_app_key="key")
    with _client(handler, settings=settings) as client:
        result = client.search(
            ["Data Analyst"],
            "Bangalore, India",
            max_results=5,
            include_remote_sources=False,
        )

    assert result.postings[0].source == "adzuna"
    assert result.postings[0].currency == "INR"
    assert result.postings[0].period == "year"
    adzuna_url = next(url for url in seen if "adzuna" in url.host)
    assert "/jobs/in/" in adzuna_url.path
    assert adzuna_url.params["what"] == "Data Analyst"
    assert adzuna_url.params["where"] == "Bangalore, India"


def test_rate_limit_is_retried_then_succeeds():
    calls = []
    slept = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        if "himalayas" in request.url.host and len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "1"})
        if "himalayas" in request.url.host:
            return httpx.Response(200, json=HIMALAYAS_PAYLOAD)
        return httpx.Response(200, json={"jobs": []})

    with _client(handler, sleep=slept.append) as client:
        result = client.search(["Data Analyst"], "Austin, Texas", max_results=5)

    assert len(result.postings) == 1
    assert slept and slept[0] >= 1


def test_exhausted_server_errors_become_a_report_not_an_exception():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    with _client(handler) as client:
        result = client.search(["Data Analyst"], "Austin, Texas", max_results=5)

    assert result.postings == []
    assert len(result.reports) == 3
    assert all(r.error for r in result.reports)
    assert len(result.errors) == 3


def test_timeouts_are_retried_and_reported():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request.url)
        raise httpx.ConnectTimeout("boom")

    with _client(handler) as client:
        result = client.search(["Data Analyst"], "Austin, Texas", max_results=5)

    assert result.postings == []
    assert len(attempts) >= 3  # max_attempts per source, at least one source
    network_reports = [r for r in result.reports if r.source != "adzuna"]
    assert all("boom" in (r.error or "") for r in network_reports)


def test_location_filter_drops_clearly_ineligible_remote_regions():
    assert not location_eligible("United States", "Bangalore, India")
    assert location_eligible("United States", "Austin, Texas")
    assert location_eligible("India", "Bangalore, India")
    assert location_eligible("Worldwide", "Bangalore, India")
    assert location_eligible("United States", "Atlantis")  # unknown place passes
    assert location_eligible(None, "Bangalore, India")


def test_remote_only_sources_are_filtered_out_for_other_countries():
    with _client(_routes()) as client:
        result = client.search(["Data Analyst"], "Bangalore, India", max_results=10)
    # Himalayas returns a US-only role and Jobicy a USA-geo role; neither is
    # eligible for Bangalore, and Adzuna has no credentials here.
    assert result.postings == []
    assert all(r.kept == 0 for r in result.reports if r.source != "adzuna")


def test_relevance_drops_off_role_postings():
    analyst = JobPosting(source="x", title="Data Analyst", description="SQL")
    manager = JobPosting(source="x", title="Account Manager", description="Sales")
    design = JobPosting(
        source="x",
        title="Director, Product Design",
        description="Partner with our data and analytics team",
    )
    assert is_relevant(analyst, ["Data Analyst"])
    assert not is_relevant(manager, ["Data Analyst"])
    assert not is_relevant(design, ["Data Analyst"])


def test_dedupe_by_source_id_and_by_content():
    postings = [
        JobPosting(source="a", source_id="1", title="Analyst", employer="X", location="Y"),
        JobPosting(source="a", source_id="1", title="Analyst", employer="X", location="Y"),
        JobPosting(source="b", source_id=None, title="Analyst", employer="X", location="Y"),
        JobPosting(source="b", source_id=None, title="Analyst", employer="X", location="Y"),
        JobPosting(source="b", source_id=None, title="Analyst", employer="Z", location="Y"),
    ]
    assert len(dedupe(postings)) == 2


def test_helpers_normalize_periods_countries_and_html():
    assert canonical_period("annual") == "year"
    assert canonical_period("hourly") == "hour"
    assert canonical_period("yearly") == "year"
    assert infer_country("Bangalore, India") == "in"
    assert infer_country("Texas, USA") == "us"
    assert infer_country("somewhere unlisted") is None
    assert strip_html("<p>a &amp; b</p>") == "a & b"
    assert strip_html(None) is None


def test_country_inference_uses_word_boundaries():
    assert infer_country("Australia") == "au"
    assert infer_country("Austria") is None
    assert infer_country("Belarus") is None
    assert infer_country("Ukraine") is None
    assert infer_country("United States") == "us"
    assert infer_country("U.S.") == "us"
    assert location_eligible("United States", "Australia") is False
    assert location_eligible("Australia", "United States") is False
    assert location_eligible("Remote worldwide", "Australia") is True


def test_tool_returns_json_and_never_raises(monkeypatch):
    from talent_scout_agent.tools import jobs as jobs_tool

    class BrokenClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            raise RuntimeError("no network")

        def __exit__(self, *exc_info):
            return False

    monkeypatch.setattr(jobs_tool, "JobsClient", BrokenClient)
    payload = json.loads(jobs_tool.search_jobs.invoke({"query": "Data Analyst", "location": "Austin"}))
    assert payload["postings"] == []
    assert payload["errors"] and "no network" in payload["errors"][0]
