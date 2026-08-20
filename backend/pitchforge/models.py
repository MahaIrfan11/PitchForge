"""Core data contracts for the PitchForge pipeline.

Everything that moves between stages is a Pydantic model defined here.
Task 1 populates `CompanyProfile`, `CoverageReport` and `Verdict`.
Tasks 2 and 3 will hang `HookCandidate` and `PitchResult` off `LeadRun`.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, HttpUrl, field_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------
# Company profile
# --------------------------------------------------------------------------


class SizeEstimate(str, Enum):
    MICRO = "micro"  # < 10 people
    SMALL = "small"  # 10-49
    MEDIUM = "medium"  # 50-249
    LARGE = "large"  # 250+
    UNKNOWN = "unknown"


class StorySignalType(str, Enum):
    FUNDING = "funding"
    GROWTH = "growth"
    PRODUCT_LAUNCH = "product_launch"
    AWARD = "award"
    HIRE = "hire"
    EXPANSION = "expansion"
    PARTNERSHIP = "partnership"


class StorySignal(BaseModel):
    """A newsworthy thing the company appears to have going on.

    `evidence_quote` MUST be verbatim from the scraped text — checked in
    `stages.profile`, and unverifiable signals are dropped.
    """

    type: StorySignalType
    summary: str = Field(description="One sentence, plain language.")
    date_text: str | None = Field(
        default=None,
        description="Date as written on the page, e.g. 'March 2026'. Null if absent.",
    )
    resolved_date: datetime | None = None
    evidence_quote: str = Field(
        description="Verbatim quote from the page that supports this signal."
    )
    source_url: str | None = None
    quote_verified: bool = False


class SizeEvidence(BaseModel):
    headcount_mentioned: int | None = None
    open_roles: int | None = None
    founded_year: int | None = None
    funding_stage_language: str | None = None
    notes: str | None = None


class CompanyProfile(BaseModel):
    name: str
    domain: str
    sector: str = Field(description="Short industry label, e.g. 'B2B fintech'.")
    description: str = Field(description="One line on what they actually do.")
    geography: str | None = Field(default=None, description="HQ city / country.")

    size_estimate: SizeEstimate = SizeEstimate.UNKNOWN
    size_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    size_evidence: SizeEvidence = Field(default_factory=SizeEvidence)

    story_signals: list[StorySignal] = Field(default_factory=list)

    # Populated by the scraper, not the LLM.
    pages_scraped: list[str] = Field(default_factory=list)
    extracted_chars: int = 0
    extraction_quality: str = "ok"  # ok | thin | low

    @property
    def verified_signals(self) -> list[StorySignal]:
        return [s for s in self.story_signals if s.quote_verified]


# --------------------------------------------------------------------------
# Media coverage
# --------------------------------------------------------------------------


class OutletTier(str, Enum):
    NATIONAL = "national"
    TRADE = "trade"
    LOCAL = "local"
    BLOG = "blog"
    WIRE = "wire"  # press-release distribution, not real coverage
    UNKNOWN = "unknown"


class Article(BaseModel):
    title: str
    url: str
    domain: str
    outlet_tier: OutletTier = OutletTier.UNKNOWN
    published: datetime | None = None
    language: str | None = None
    provider: str = "unknown"  # gdelt | google_news | fake

    @field_validator("published")
    @classmethod
    def _tz_aware(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            return v.replace(tzinfo=timezone.utc)
        return v


class CoverageReport(BaseModel):
    article_count: int = 0
    distinct_outlets: int = 0
    tier_counts: dict[str, int] = Field(default_factory=dict)
    highest_tier: OutletTier = OutletTier.UNKNOWN
    most_recent: datetime | None = None
    articles: list[Article] = Field(default_factory=list)
    queries_used: list[str] = Field(default_factory=list)
    providers_ok: list[str] = Field(default_factory=list)
    providers_failed: list[str] = Field(default_factory=list)
    provider_errors: dict[str, str] = Field(
        default_factory=dict,
        description="Provider name -> why it failed. Without this a broken "
        "provider is indistinguishable from a company with no press.",
    )
    checked: bool = Field(
        default=True,
        description="False when no provider succeeded. Zero articles then means "
        "'we could not look', not 'there is no coverage' — the difference decides "
        "whether a verdict can be issued at all.",
    )
    ambiguous: bool = Field(
        default=False,
        description="True when only the loose name query returned hits, so results "
        "may be about a different company with the same name.",
    )
    self_published_filtered: int = 0


# --------------------------------------------------------------------------
# Scoring + verdict
# --------------------------------------------------------------------------


class Scores(BaseModel):
    """The two numbers the verdict is made from. That's deliberately all."""

    story_signals: int = Field(ge=0, description="Verified newsworthy things on the site.")
    articles_found: int = Field(ge=0, description="Press articles found in the last 3 months.")

    @property
    def rank(self) -> tuple[int, int]:
        """Sort key: most signals first, then least existing coverage."""
        return (self.story_signals, -self.articles_found)


class VerdictLabel(str, Enum):
    PITCH = "PITCH"
    MAYBE = "MAYBE"
    SKIP = "SKIP"
    LOW_DATA = "LOW_DATA"


class Verdict(BaseModel):
    label: VerdictLabel
    reason: str
    scores: Scores | None = None
    profile: CompanyProfile | None = None
    coverage: CoverageReport | None = None
    evidence: list[str] = Field(
        default_factory=list,
        description="Verbatim quotes the verdict rests on, for human audit.",
    )


# --------------------------------------------------------------------------
# Task 2 — the timely hook
# --------------------------------------------------------------------------


class HookStrength(str, Enum):
    STRONG = "strong"  # obvious, credible link
    THIN = "thin"      # defensible but a reach
    FORCED = "forced"  # not a real link — dropped, never returned


class HookCandidate(BaseModel):
    """A recent news story this company can credibly comment on.

    `source_url` and `published` are required, not optional — without a real article, it's a guess.
    """

    topic: str = Field(description="What the news is about, in a few words.")
    why_now: str = Field(description="The event and when it happened.")
    company_angle: str = Field(description="Why this company specifically can speak to it.")
    strength: HookStrength

    source_title: str
    source_url: str
    source_domain: str
    published: datetime
    days_old: int


# --------------------------------------------------------------------------
# Task 3 — write the pitch, then attack it
# --------------------------------------------------------------------------


class PitchDraft(BaseModel):
    subject: str = Field(description="Email subject line a journalist would open.")
    body: str = Field(description="The pitch itself, about 120 words.")
    angle: str = Field(description="The story being offered, in one sentence.")
    proof_points: list[str] = Field(
        default_factory=list,
        description="Specific, checkable claims. Each should trace back to the "
        "company's own site or the news article.",
    )
    target_outlets: list[str] = Field(
        default_factory=list, description="Two or three outlets or desks to send this to."
    )


class CriticVerdict(str, Enum):
    KILL = "kill"          # not fixable — the angle itself is wrong
    REVISE = "revise"      # fixable problems
    SURVIVES = "survives"  # send it


class Objection(BaseModel):
    """One thing wrong with the pitch. `quote` must actually appear in the draft — checked,
    to stop a critic inventing problems."""

    problem: str = Field(description="What is wrong, in one sentence.")
    quote: str = Field(description="The exact text from the pitch that is the problem.")
    fix: str = Field(description="What would fix it.")


class Critique(BaseModel):
    """A skeptical editor's response to a pitch."""

    verdict: CriticVerdict
    objections: list[Objection] = Field(default_factory=list)
    note: str | None = None


class PitchRound(BaseModel):
    number: int
    draft: PitchDraft
    critique: Critique


class PitchResult(BaseModel):
    """The final pitch plus every rejected attempt — kept so a consultant can see what was discarded."""

    final: PitchDraft | None = None
    survived: bool = False
    rounds: list[PitchRound] = Field(default_factory=list)
    note: str | None = None

    @property
    def rounds_used(self) -> int:
        return len(self.rounds)

    def target_outlets_line(self) -> str:
        return ", ".join(self.final.target_outlets) if self.final else ""


# --------------------------------------------------------------------------
# Run envelope
# --------------------------------------------------------------------------


class RunStatus(str, Enum):
    PENDING = "pending"
    SCRAPING = "scraping"
    PROFILING = "profiling"
    CHECKING_COVERAGE = "checking_coverage"
    SCORING = "scoring"
    FINDING_HOOKS = "finding_hooks"
    WRITING_PITCH = "writing_pitch"
    DONE = "done"
    ERROR = "error"


class LeadRun(BaseModel):
    id: str
    url: str
    status: RunStatus = RunStatus.PENDING
    created_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    duration_ms: int | None = None
    error: str | None = None

    qualification: Verdict | None = None  # Task 1
    hooks: list[HookCandidate] = Field(default_factory=list)  # Task 2
    hooks_note: str | None = Field(
        default=None,
        description="Why there are no hooks, when there are none. An empty list "
        "with no explanation is indistinguishable from a stage that never ran.",
    )
    pitch: PitchResult | None = None  # Task 3


class QualifyRequest(BaseModel):
    url: HttpUrl
    max_pages: int = Field(default=7, ge=1, le=15)


class BatchRequest(BaseModel):
    urls: list[HttpUrl] = Field(min_length=1, max_length=25)
    max_pages: int = Field(default=7, ge=1, le=15)
