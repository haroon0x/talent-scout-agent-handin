"""Deterministic analysis helpers.

Every number in the brief comes from these pure functions over real postings,
so each figure traces back. The model extracts per-posting skills, writes the
brief and assigns confidence; merging, counting and salary statistics stay here.
"""

import statistics
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta

from talent_scout_agent.models import JobPosting
from talent_scout_agent.sources import canonical_period, infer_country

# Canonical name keyed by lowercase variant.
SKILL_ALIASES = {
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "js": "JavaScript",
    "javascript": "JavaScript",
    "ts": "TypeScript",
    "typescript": "TypeScript",
    "k8s": "Kubernetes",
    "kubernetes": "Kubernetes",
    "ml": "Machine Learning",
    "machine learning": "Machine Learning",
    "golang": "Go",
    "go": "Go",
    "node": "Node.js",
    "nodejs": "Node.js",
    "node.js": "Node.js",
    "amazon web services": "AWS",
    "aws": "AWS",
    "google cloud": "GCP",
    "gcp": "GCP",
    "sql server": "SQL Server",
    "mssql": "SQL Server",
}

COUNTRY_CURRENCY = {
    "us": "USD",
    "in": "INR",
    "gb": "GBP",
    "ca": "CAD",
    "au": "AUD",
    "nz": "NZD",
    "sg": "SGD",
    "de": "EUR",
    "fr": "EUR",
    "nl": "EUR",
    "br": "BRL",
    "mx": "MXN",
    "za": "ZAR",
}

PERIOD_MULTIPLIER = {"year": 1.0, "month": 12.0, "hour": 2080.0, "day": 260.0}


def canonical_skill(name: str) -> str:
    cleaned = " ".join(name.strip().split())
    return SKILL_ALIASES.get(cleaned.lower(), cleaned)


def count_skills(posting_skills: Iterable[Iterable[str]]) -> Counter:
    """Count skills once per posting, variants merged."""
    counts: Counter = Counter()
    for skills in posting_skills:
        seen = {canonical_skill(skill) for skill in skills if skill and skill.strip()}
        counts.update(seen)
    return counts


def salary_stats(values: Sequence[float]) -> dict | None:
    """Median and middle 50% (quartiles). None when no values."""
    clean = sorted(float(v) for v in values if v is not None)
    if not clean:
        return None
    median = statistics.median(clean)
    if len(clean) >= 4:
        q1, _, q3 = statistics.quantiles(clean, n=4, method="inclusive")
    else:
        q1, q3 = clean[0], clean[-1]
    return {"median": median, "p25": q1, "p75": q3, "count": len(clean)}


def market_currency(location: str | None, postings: Sequence[JobPosting]) -> str | None:
    """The currency to report in: the market's, else the most common one seen."""
    country = infer_country(location)
    if country and country in COUNTRY_CURRENCY:
        return COUNTRY_CURRENCY[country]
    currencies = Counter(
        p.currency.strip().upper() for p in postings if p.currency
    )
    return currencies.most_common(1)[0][0] if currencies else None


def annual_value(posting: JobPosting) -> tuple[float, bool] | None:
    """Annualized midpoint, and whether a missing period was assumed to be yearly."""
    low, high = posting.salary_min, posting.salary_max
    if low is None and high is None:
        return None
    if low is not None and high is not None:
        value = (low + high) / 2
    else:
        value = low if low is not None else high
    period = canonical_period(posting.period)
    assumed = period is None
    if period is None:
        period = "year"
    multiplier = PERIOD_MULTIPLIER.get(period)
    if multiplier is None or value is None:
        return None
    return float(value) * multiplier, assumed


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def build_facts(
    postings: Sequence[JobPosting],
    location: str | None,
    *,
    now: datetime | None = None,
    min_postings: int = 30,
) -> dict:
    """Compute the fact sheet every brief number must trace back to."""
    now = now or datetime.now(tz=UTC)
    currency = market_currency(location, postings)

    employers = Counter(
        posting.employer.strip()
        for posting in postings
        if posting.employer and posting.employer.strip()
    )

    annual_values: list[float] = []
    missing_salary = 0
    excluded_currency = 0
    assumed_period = 0
    for posting in postings:
        if posting.salary_min is None and posting.salary_max is None:
            missing_salary += 1
            continue
        if (
            currency
            and posting.currency
            and posting.currency.strip().upper() != currency.upper()
        ):
            excluded_currency += 1
            continue
        if currency and not posting.currency:
            excluded_currency += 1
            continue
        annual = annual_value(posting)
        if annual is None:
            missing_salary += 1
            continue
        value, assumed = annual
        annual_values.append(value)
        assumed_period += int(assumed)

    salary = salary_stats(annual_values)
    disclosed = len(annual_values)
    share = disclosed / len(postings) if postings else 0.0

    dated = 0
    recent_30d = 0
    cutoff = now - timedelta(days=30)
    for posting in postings:
        parsed = _parse_date(posting.posted_at)
        if parsed is None:
            continue
        dated += 1
        if parsed >= cutoff:
            recent_30d += 1

    skills = count_skills(posting.skills for posting in postings)

    distinct_employers = len(employers)

    facts = {
        "market_currency": currency,
        "relevant_postings": len(postings),
        "distinct_employers": distinct_employers,
        "top_employers": [
            {"employer": name, "count": count}
            for name, count in employers.most_common(5)
        ],
        "dated_postings": dated,
        "recent_30d": recent_30d,
        "salary": {
            "currency": currency,
            "period": "year",
            "median": salary["median"] if salary else None,
            "p25": salary["p25"] if salary else None,
            "p75": salary["p75"] if salary else None,
            "disclosed": disclosed,
            "share": round(share, 3),
            "missing": missing_salary,
            "excluded_currency": excluded_currency,
            "assumed_year_period": assumed_period,
        },
        "skills": [
            {"skill": name, "count": count} for name, count in skills.most_common(20)
        ],
    }
    return facts


def batch_postings(
    postings: Sequence[JobPosting],
    *,
    max_items: int = 50,
    max_chars: int = 60_000,
) -> list[list[JobPosting]]:
    """Split postings into context-sized batches, preserving order."""
    batches: list[list[JobPosting]] = []
    current: list[JobPosting] = []
    chars = 0
    for posting in postings:
        size = len(posting.title) + len(posting.description or "")
        if current and (len(current) >= max_items or chars + size > max_chars):
            batches.append(current)
            current = []
            chars = 0
        current.append(posting)
        chars += size
    if current:
        batches.append(current)
    return batches
