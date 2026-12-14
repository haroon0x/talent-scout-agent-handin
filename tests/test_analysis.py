from talent_scout_agent.analysis import (
    annual_value,
    batch_postings,
    build_facts,
    count_skills,
    salary_stats,
)
from talent_scout_agent.models import JobPosting


def test_salary_stats_median_and_middle_half():
    stats = salary_stats([40_000, 50_000, 60_000, 70_000, 80_000])
    assert stats == {"median": 60_000, "p25": 50_000, "p75": 70_000, "count": 5}


def test_salary_stats_empty_is_none():
    assert salary_stats([]) is None


def test_skills_merged_and_counted_once_per_posting():
    counts = count_skills(
        [
            ["Postgres", "PostgreSQL", "Python"],
            ["postgresql", "Python"],
        ]
    )
    assert counts["PostgreSQL"] == 2
    assert counts["Python"] == 2


def test_currency_comparison_is_case_insensitive():
    postings = [
        JobPosting(
            source="x",
            title="Data Analyst",
            salary_min=100_000,
            currency="usd",
            period="year",
        ),
        JobPosting(
            source="x",
            title="Data Analyst",
            salary_min=90_000,
            currency="USD",
            period="year",
        ),
    ]
    facts = build_facts(postings, "Austin, Texas")
    assert facts["salary"]["currency"] == "USD"
    assert facts["salary"]["disclosed"] == 2
    assert facts["salary"]["excluded_currency"] == 0


def test_annual_value_annualizes_hourly_and_assumes_missing_periods():
    hourly = JobPosting(
        source="x",
        title="Data Analyst",
        salary_min=50,
        salary_max=60,
        currency="USD",
        period="hour",
    )
    value, assumed = annual_value(hourly)
    assert value == 55 * 2080
    assert assumed is False

    missing_period = JobPosting(
        source="x",
        title="Data Analyst",
        salary_min=100_000,
        salary_max=100_000,
        currency="USD",
    )
    value, assumed = annual_value(missing_period)
    assert value == 100_000
    assert assumed is True


def test_batch_postings_splits_by_item_count():
    postings = [
        JobPosting(source="x", title="Data Analyst", description="b" * 10)
        for _ in range(5)
    ]
    batches = batch_postings(postings, max_items=2)
    assert [len(batch) for batch in batches] == [2, 2, 1]
