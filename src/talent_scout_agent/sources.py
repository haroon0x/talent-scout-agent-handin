"""Job-source clients: Adzuna, Himalayas and Jobicy.

Each client fetches real postings over HTTP and normalizes them into
``JobPosting`` records. Network behaviour is deliberately forgiving: a
rate limit, timeout or server error is retried a couple of times and then
reported as a ``SourceReport`` failure, so callers keep whatever postings
other sources returned instead of crashing the run.

Only these three sources are wired. Adzuna is the only one that searches
by city and returns on-site roles; Himalayas and Jobicy are keyless but
remote-only, so their ``location`` is an eligibility region rather than a
job city.
"""

from __future__ import annotations

import html
import json
import re
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from talent_scout_agent.config import Settings
from talent_scout_agent.models import JobPosting

USER_AGENT = "talent-scout-agent/0.1 (assessment; contact: repo owner)"
DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_MAX_ATTEMPTS = 3

HIMALAYAS_URL = "https://himalayas.app/jobs/api"
JOBICY_URL = "https://jobicy.com/api/v2/remote-jobs"
ADZUNA_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"

# Adzuna prices salaries annually in the market's own currency.
ADZUNA_CURRENCY = {
    "gb": "GBP",
    "us": "USD",
    "ca": "CAD",
    "au": "AUD",
    "nz": "NZD",
    "in": "INR",
    "sg": "SGD",
    "de": "EUR",
    "fr": "EUR",
    "nl": "EUR",
    "it": "EUR",
    "es": "EUR",
    "at": "EUR",
    "be": "EUR",
    "ch": "CHF",
    "pl": "PLN",
    "br": "BRL",
    "mx": "MXN",
    "za": "ZAR",
}

# Location aliases: every alias group is one country. Used to decide whether
# a remote-only posting's eligibility region could contain the wanted place,
# and to pick Adzuna's country market.
COUNTRY_ALIASES: dict[str, tuple[str, ...]] = {
    "us": (
        "united states",
        "usa",
        "u.s.",
        "us",
        "america",
        "texas",
        "california",
        "new york",
        "seattle",
        "austin",
        "boston",
        "chicago",
        "denver",
        "atlanta",
        "san francisco",
    ),
    "in": (
        "india",
        "bangalore",
        "bengaluru",
        "mumbai",
        "delhi",
        "new delhi",
        "hyderabad",
        "pune",
        "chennai",
        "gurgaon",
        "gurugram",
        "noida",
    ),
    "gb": (
        "united kingdom",
        "uk",
        "england",
        "scotland",
        "wales",
        "london",
        "manchester",
        "edinburgh",
    ),
    "ca": ("canada", "toronto", "vancouver", "montreal", "ottawa"),
    "au": ("australia", "sydney", "melbourne", "brisbane", "perth"),
    "de": ("germany", "berlin", "munich", "hamburg", "frankfurt"),
    "fr": ("france", "paris", "lyon"),
    "nl": ("netherlands", "amsterdam", "rotterdam"),
    "sg": ("singapore",),
    "nz": ("new zealand", "auckland", "wellington"),
    "br": ("brazil", "sao paulo", "rio de janeiro"),
    "mx": ("mexico", "mexico city"),
    "za": ("south africa", "cape town", "johannesburg"),
}

REMOTE_ANYWHERE = ("anywhere", "worldwide", "global", "remote")

# Words that carry no role signal when matching titles.
_ROLE_STOPWORDS = {
    "a",
    "an",
    "and",
    "at",
    "for",
    "in",
    "of",
    "or",
    "the",
    "to",
    "with",
    "senior",
    "junior",
    "staff",
    "principal",
    "lead",
    "i",
    "ii",
    "iii",
}


class SourceError(RuntimeError):
    """A source could not deliver usable postings."""


@dataclass
class SourceReport:
    """What one source did on one search, for the brief's run notes."""

    source: str
    fetched: int = 0
    kept: int = 0
    error: str | None = None

    def model_dump(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "fetched": self.fetched,
            "kept": self.kept,
            "error": self.error,
        }


@dataclass
class SearchResult:
    """Normalized, deduplicated postings plus per-source outcomes."""

    postings: list[JobPosting] = field(default_factory=list)
    reports: list[SourceReport] = field(default_factory=list)

    @property
    def errors(self) -> list[str]:
        return [f"{r.source}: {r.error}" for r in self.reports if r.error]

    def model_dump(self) -> dict[str, Any]:
        return {
            "postings": [p.model_dump() for p in self.postings],
            "sources": [r.model_dump() for r in self.reports],
            "errors": self.errors,
        }


def strip_html(value: str | None) -> str | None:
    """Plain text from an HTML fragment, whitespace collapsed."""
    if not value:
        return None
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", value, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = " ".join(text.split())
    return text or None


def _truncate(value: str | None, limit: int) -> str | None:
    if value is None or len(value) <= limit:
        return value
    return value[:limit].rstrip() + "…"


def _iso(value: Any) -> str | None:
    """ISO-8601 UTC from an epoch number or an already-formatted date string."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return str(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).isoformat()
    return None


def canonical_period(value: str | None) -> str | None:
    """Collapse source spellings to year/month/hour (no currency conversion)."""
    if not value:
        return None
    key = value.strip().lower()
    if key in {"year", "yearly", "annual", "annually", "per year", "yearly salary"}:
        return "year"
    if key in {"month", "monthly", "per month"}:
        return "month"
    if key in {"hour", "hourly", "per hour"}:
        return "hour"
    if key in {"day", "daily", "per day"}:
        return "day"
    return key


def _alias_in(alias: str, text: str) -> bool:
    """Match a country or city alias as a whole word.

    Substring matching turns "Australia", "Austria" and "Belarus" into the US,
    and "Ukraine" into the UK. Word boundaries keep aliases from firing inside
    another place name.
    """
    pattern = rf"(?<!\w){re.escape(alias)}(?!\w)"
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def infer_country(location: str | None) -> str | None:
    """Adzuna market code from a free-text location, if the place is known."""
    if not location:
        return None
    text = location.strip().lower()
    for country, aliases in COUNTRY_ALIASES.items():
        if any(_alias_in(alias, text) for alias in aliases):
            return country
    return None


def location_eligible(location_value: str | None, wanted: str | None) -> bool:
    """Whether a posting's eligibility region could include the wanted place.

    Unknown places pass: the filter removes clear mismatches, it never guesses
    a negative. Remote-anywhere postings always pass.
    """
    restrictions = (location_value or "").strip().lower()
    if not restrictions or not wanted:
        return True
    if any(tag in restrictions for tag in REMOTE_ANYWHERE):
        return True
    wanted_country = infer_country(wanted)
    if wanted_country is None:
        return True
    return any(
        _alias_in(alias, restrictions)
        for alias in COUNTRY_ALIASES[wanted_country]
    )


def role_tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9+#]+", title.lower())
    return {word for word in words if word not in _ROLE_STOPWORDS and len(word) > 1}


def is_relevant(posting: JobPosting, title_variants: Sequence[str]) -> bool:
    """Cheap relevance gate: does the posting title match a title variant?

    The title is the one field every source fills consistently, and a
    description often mentions a role it is not about ("work with our data
    team"), so matching the title keeps precision up. One shared meaningful
    token is enough: "Data Analyst" still keeps "Data Engineer" when the
    plan asks for it, but "Director, Product Design" is dropped even if its
    description says "data". The LLM plans better queries; this only drops
    obvious noise.
    """
    wanted = set()
    for variant in title_variants:
        wanted |= role_tokens(variant)
    if not wanted:
        return True
    title_tokens = role_tokens(posting.title)
    return bool(wanted & title_tokens)


def dedupe(postings: Iterable[JobPosting]) -> list[JobPosting]:
    """Drop duplicates by source id and by title/employer/location."""
    seen_ids: set[tuple[str, str]] = set()
    seen_content: set[tuple[str, str, str]] = set()
    unique: list[JobPosting] = []
    for posting in postings:
        if posting.source_id:
            key = (posting.source, posting.source_id)
            if key in seen_ids:
                continue
            seen_ids.add(key)
        content = (
            " ".join(posting.title.lower().split()),
            " ".join((posting.employer or "").lower().split()),
            " ".join((posting.location or "").lower().split()),
        )
        if content in seen_content:
            continue
        seen_content.add(content)
        unique.append(posting)
    return unique


def _sort_key(posting: JobPosting) -> tuple[int, str]:
    # Newest first; postings without a date go last, deterministically ordered.
    return (0 if posting.posted_at else 1, posting.posted_at or posting.title.lower())


class JobsClient:
    """HTTP client for the job sources, with retries and partial failure."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Any = time.sleep,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        max_description_chars: int = 2000,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self._sleep = sleep
        self._max_attempts = max_attempts
        self._max_description_chars = max_description_chars
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> JobsClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- transport -------------------------------------------------------

    def _get(self, url: str, params: dict[str, Any]) -> Any:
        """GET JSON, retrying rate limits and transient failures.

        Raises SourceError when every attempt failed or the response was a
        non-retryable client error or unparseable body.
        """
        delay = 0.5
        last_error = "unknown error"
        for attempt in range(1, self._max_attempts + 1):
            try:
                response = self._client.get(url, params=params)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code == 200:
                    try:
                        return response.json()
                    except ValueError:
                        raise SourceError("response was not JSON") from None
                if response.status_code == 429 or response.status_code >= 500:
                    last_error = f"HTTP {response.status_code}"
                    retry_after = response.headers.get("retry-after")
                    if retry_after and retry_after.isdigit():
                        delay = max(delay, min(float(retry_after), 5.0))
                else:
                    raise SourceError(f"HTTP {response.status_code}")
            if attempt < self._max_attempts:
                self._sleep(delay)
                delay *= 2
        raise SourceError(f"gave up after {self._max_attempts} attempts ({last_error})")

    # -- sources ---------------------------------------------------------

    def _himalayas(self, titles: Sequence[str], location: str, limit: int) -> list[JobPosting]:
        postings: list[JobPosting] = []
        url = HIMALAYAS_URL
        params: dict[str, Any] = {"limit": min(max(limit, 1), 100)}
        for title in titles:
            params["q"] = title
            data = self._get(url, params)
            for job in data.get("jobs") or []:
                postings.append(self._normalize_himalayas(job, location))
            if len(postings) >= limit:
                break
        return postings

    def _normalize_himalayas(self, job: dict[str, Any], location: str) -> JobPosting:
        restrictions = job.get("locationRestrictions") or []
        return JobPosting(
            source="himalayas",
            source_id=job.get("guid"),
            title=(job.get("title") or "").strip() or "Untitled role",
            employer=job.get("companyName"),
            location=", ".join(restrictions) or "Remote",
            description=_truncate(
                strip_html(job.get("description")), self._max_description_chars
            ),
            posted_at=_iso(job.get("pubDate")),
            salary_min=_number(job.get("minSalary")),
            salary_max=_number(job.get("maxSalary")),
            currency=job.get("currency"),
            period=canonical_period(job.get("salaryPeriod")),
        )

    def _jobicy(self, titles: Sequence[str], location: str, limit: int) -> list[JobPosting]:
        postings: list[JobPosting] = []
        params: dict[str, Any] = {"count": min(max(limit, 1), 50)}
        country = infer_country(location)
        if country == "us":
            params["geo"] = "usa"
        elif country == "in":
            params["geo"] = "india"
        elif country in {"gb", "de", "fr", "nl"}:
            params["geo"] = "europe"
        for title in titles:
            params["tag"] = title
            data = self._get(JOBICY_URL, params)
            for job in data.get("jobs") or []:
                postings.append(self._normalize_jobicy(job))
            if len(postings) >= limit:
                break
        return postings

    def _normalize_jobicy(self, job: dict[str, Any]) -> JobPosting:
        return JobPosting(
            source="jobicy",
            source_id=str(job["id"]) if job.get("id") is not None else job.get("jobSlug"),
            title=(job.get("jobTitle") or "").strip() or "Untitled role",
            employer=job.get("companyName"),
            location=job.get("jobGeo") or None,
            description=_truncate(
                strip_html(job.get("jobDescription")), self._max_description_chars
            ),
            posted_at=_iso(job.get("pubDate")),
            salary_min=_number(job.get("salaryMin")),
            salary_max=_number(job.get("salaryMax")),
            currency=job.get("salaryCurrency"),
            period=canonical_period(job.get("salaryPeriod")),
        )

    def _adzuna(self, titles: Sequence[str], location: str, limit: int) -> list[JobPosting]:
        if not (self.settings.adzuna_app_id and self.settings.adzuna_app_key):
            raise SourceError("no ADZUNA_APP_ID / ADZUNA_API_KEY configured")
        country = self.settings.adzuna_country or infer_country(location) or "us"
        currency = ADZUNA_CURRENCY.get(country)
        postings: list[JobPosting] = []
        for title in titles:
            data = self._get(
                ADZUNA_URL.format(country=country),
                {
                    "app_id": self.settings.adzuna_app_id,
                    "app_key": self.settings.adzuna_app_key,
                    "what": title,
                    "where": location,
                    "results_per_page": min(max(limit, 1), 50),
                    "sort_by": "date",
                },
            )
            for job in data.get("results") or []:
                postings.append(self._normalize_adzuna(job, currency))
            if len(postings) >= limit:
                break
        return postings

    def _normalize_adzuna(
        self, job: dict[str, Any], currency: str | None
    ) -> JobPosting:
        company = job.get("company") or {}
        place = job.get("location") or {}
        return JobPosting(
            source="adzuna",
            source_id=str(job["id"]) if job.get("id") is not None else None,
            title=(job.get("title") or "").strip() or "Untitled role",
            employer=company.get("display_name"),
            location=place.get("display_name"),
            description=_truncate(
                strip_html(job.get("description")), self._max_description_chars
            ),
            posted_at=_iso(job.get("created")),
            salary_min=_number(job.get("salary_min")),
            salary_max=_number(job.get("salary_max")),
            currency=currency,
            period="year",
        )

    # -- orchestration ---------------------------------------------------

    def search(
        self,
        titles: Sequence[str],
        location: str,
        *,
        max_results: int = 40,
        include_remote_sources: bool = True,
        relevance_filter: bool = True,
    ) -> SearchResult:
        """Query every enabled source, normalize, dedupe and trim.

        A failing source never stops the others; its ``SourceReport`` carries
        the reason and the callers decide what to do about thin results.
        """
        clean_titles = [t.strip() for t in titles if t and t.strip()] or [""]
        per_source = max(max_results, 1)
        result = SearchResult()

        runners: list[tuple[str, Any]] = [("adzuna", self._adzuna)]
        if include_remote_sources:
            runners = [("himalayas", self._himalayas), ("jobicy", self._jobicy)] + runners

        for name, runner in runners:
            report = SourceReport(source=name)
            try:
                fetched = runner(clean_titles, location, per_source)
            except SourceError as exc:
                report.error = str(exc)
                result.reports.append(report)
                continue
            except Exception as exc:  # noqa: BLE001 - never crash on a source
                report.error = f"unexpected {type(exc).__name__}: {exc}"
                result.reports.append(report)
                continue

            report.fetched = len(fetched)
            candidates = fetched
            if relevance_filter:
                candidates = [p for p in candidates if is_relevant(p, clean_titles)]
            candidates = [p for p in candidates if location_eligible(p.location, location)]
            report.kept = len(candidates)
            result.postings.extend(candidates)
            result.reports.append(report)

        result.postings = dedupe(result.postings)
        result.postings.sort(key=_sort_key)
        result.postings = result.postings[:max_results]
        return result


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def search_jobs_data(
    title: str,
    location: str,
    *,
    max_results: int = 40,
    settings: Settings | None = None,
    client: JobsClient | None = None,
) -> dict[str, Any]:
    """Search helper returning JSON-ready data; the tool wraps this."""
    owns_client = client is None
    client = client or JobsClient(settings)
    try:
        result = client.search([title], location, max_results=max_results)
    finally:
        if owns_client:
            client.close()
    return result.model_dump()


def to_json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False)
