"""Pydantic schemas: normalized postings in, structured brief out."""

from typing import Literal

from pydantic import BaseModel, Field


class JobPosting(BaseModel):
    """One posting normalized across job and search sources."""

    source: str  # e.g. "adzuna", "exa", future source name
    source_id: str | None = None
    title: str
    employer: str | None = None
    location: str | None = None
    description: str | None = None
    posted_at: str | None = None  # ISO date/datetime string as supplied
    salary_min: float | None = None
    salary_max: float | None = None
    currency: str | None = None
    period: str | None = None  # "year", "month", "hour" as supplied
    skills: list[str] = Field(default_factory=list)


class SearchPlan(BaseModel):
    titles: list[str]
    location: str
    date_range_days: int | None = None
    target_count: int = 50
    broaden_level: int = 0  # 0 original, 1-2 broadened retries


class ClarityVerdict(BaseModel):
    """The model's judgement of whether the request needs a clarifying pause."""

    needs_clarification: bool
    questions: list[str] = Field(default_factory=list, max_length=3)


class BroadenRequest(BaseModel):
    """A wider search proposed after a thin fetch round."""

    titles: list[str]
    date_range_days: int = Field(default=60, ge=1, le=365)
    reason: str


class PostingSkills(BaseModel):
    posting_id: str
    skills: list[str] = Field(default_factory=list)


class SkillBatch(BaseModel):
    """Per-posting skill extraction for one batch of postings."""

    postings: list[PostingSkills] = Field(default_factory=list)


class WebPosting(BaseModel):
    """A job ad the model extracted from a page it read on the open web."""

    title: str
    employer: str | None = None
    location: str | None = None
    description: str | None = None
    posted_at: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    currency: str | None = None
    period: str | None = None
    source_url: str


class WebPostingBatch(BaseModel):
    postings: list[WebPosting] = Field(default_factory=list)


Confidence = Literal["High", "Medium", "Low"]
HiringOutlook = Literal["Favourable", "Competitive", "Hard to fill"]


class Insight(BaseModel):
    text: str
    confidence: Confidence  # the model's judgement, never set by Python
    evidence_count: int  # postings behind this insight


class Recommendations(BaseModel):
    suggested_title: str
    salary_band: str
    top_skills: list[str]


class MarketContextItem(BaseModel):
    """A research finding that is not a posting statistic."""

    text: str
    sources: list[str] = Field(default_factory=list)


class RunNotes(BaseModel):
    questions_asked: list[str] = Field(default_factory=list)
    answers_given: list[str] = Field(default_factory=list)
    postings_analysed: int = 0
    assumptions: list[str] = Field(default_factory=list)
    retries: int = 0


class BriefDraft(BaseModel):
    """The brief as the model writes it; Python only checks and assembles notes."""

    summary: str
    insights: list[Insight] = Field(default_factory=list)
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    outlook_reason: str
    market_context: list[MarketContextItem] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class Brief(BaseModel):
    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    outlook_reason: str
    market_context: list[MarketContextItem] = Field(default_factory=list)
    run_notes: RunNotes
