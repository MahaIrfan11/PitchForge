"""Stage 1b — turn scraped text into a structured, evidence-anchored profile."""

from __future__ import annotations

import difflib
import logging
import re
from datetime import datetime, timezone

from dateutil import parser as date_parser
from pydantic import BaseModel, Field

from ..llm import LLMClient
from ..models import (
    CompanyProfile,
    SizeEstimate,
    SizeEvidence,
    StorySignal,
    StorySignalType,
)
from ..scraping.fetcher import ScrapeResult

log = logging.getLogger(__name__)


class ProfileExtraction(BaseModel):
    """Structured facts about a company, extracted from its own website."""

    name: str = Field(description="The company's own name, as it writes it.")
    sector: str = Field(description="Short industry label, e.g. 'B2B fintech', 'commercial roofing'.")
    description: str = Field(description="One plain sentence on what they actually do.")
    geography: str | None = Field(default=None, description="HQ city and country if stated.")
    size_estimate: SizeEstimate = Field(
        description=(
            "micro (<10 staff), small (10-49), medium (50-249), large (250+), or unknown. "
            "Base this on stated headcount, team page size, number of open roles, "
            "office count, and how the company positions itself."
        )
    )
    size_confidence: float = Field(ge=0.0, le=1.0, description="0 to 1.")
    size_evidence: SizeEvidence = Field(default_factory=SizeEvidence)
    story_signals: list[StorySignal] = Field(
        default_factory=list,
        description=(
            "Newsworthy developments. Only include something if the page says it. "
            "Every signal needs a verbatim evidence_quote copied exactly from the "
            "text — do not paraphrase the quote, and do not invent signals to fill "
            "the list. An empty list is a valid and useful answer."
        ),
    )


SYSTEM = """You extract structured facts about companies from their own website text for a PR agency's lead-qualification pipeline.

Rules you must follow:
1. Only state what the text supports. If the text does not say how big the company is, answer "unknown" — do not infer size from how polished the website looks.
2. Every story signal must carry a verbatim quote copied character-for-character from the supplied text. Quotes that do not appear in the text are discarded downstream and make the profile useless.
3. An empty story_signals list is a correct answer for a company with nothing going on. Most companies have nothing going on. Do not manufacture signals.
4. Prefer recent, specific, checkable developments (a named funding round, a launched product, a stated headcount jump) over vague marketing claims ("we're growing fast", "industry-leading")."""


PROMPT_TEMPLATE = """Below is text scraped from {domain}, page by page.

{text}

Extract the company profile. Remember: verbatim quotes only, and an empty story_signals list is fine if there is genuinely nothing newsworthy on these pages."""


# --------------------------------------------------------------------------
# Quote verification
# --------------------------------------------------------------------------

_WS = re.compile(r"\s+")


def _normalise(text: str) -> str:
    return _WS.sub(" ", text).strip().lower()


def verify_quote(quote: str, haystack_normalised: str, *, threshold: float = 0.88) -> bool:
    """True if `quote` really appears in the scraped text.

    Exact (whitespace-normalised) substring first. Falls back to a fuzzy window
    match so that a quote differing only by a smart-quote or an ellipsis still
    passes, while a fabricated one does not.
    """
    needle = _normalise(quote)
    if len(needle) < 12:
        return False
    if needle in haystack_normalised:
        return True

    window = len(needle)
    if window > len(haystack_normalised):
        return False
    step = max(1, window // 4)
    matcher = difflib.SequenceMatcher(autojunk=False)
    matcher.set_seq2(needle)
    for start in range(0, len(haystack_normalised) - window + 1, step):
        matcher.set_seq1(haystack_normalised[start : start + window])
        if matcher.quick_ratio() < threshold:
            continue
        if matcher.ratio() >= threshold:
            return True
    return False


def _locate_source_url(quote: str, scrape: ScrapeResult) -> str | None:
    needle = _normalise(quote)
    for page in scrape.pages:
        if needle in _normalise(page.text):
            return page.url
    return None


def _resolve_date(date_text: str | None) -> datetime | None:
    if not date_text:
        return None
    try:
        parsed = date_parser.parse(date_text, fuzzy=True, default=datetime(2000, 1, 1))
    except (ValueError, OverflowError, TypeError):
        return None
    if parsed.year < 1990:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    # A "date" in the future is a parse artefact (version numbers, prices).
    if parsed > datetime.now(timezone.utc):
        return None
    return parsed


# --------------------------------------------------------------------------


async def build_profile(
    scrape: ScrapeResult, llm: LLMClient, *, max_chars: int = 60_000
) -> CompanyProfile:
    text = scrape.combined_text(max_chars=max_chars)
    extraction = await llm.complete_model(
        ProfileExtraction,
        system=SYSTEM,
        prompt=PROMPT_TEMPLATE.format(domain=scrape.domain, text=text),
    )

    haystack = _normalise(" ".join(p.text for p in scrape.pages))
    signals: list[StorySignal] = []
    dropped = 0
    for signal in extraction.story_signals:
        verified = verify_quote(signal.evidence_quote, haystack)
        if not verified:
            dropped += 1
            log.info(
                "dropping unverifiable %s signal on %s: %r",
                signal.type.value,
                scrape.domain,
                signal.evidence_quote[:80],
            )
            continue
        signals.append(
            signal.model_copy(
                update={
                    "quote_verified": True,
                    "resolved_date": _resolve_date(signal.date_text),
                    "source_url": signal.source_url
                    or _locate_source_url(signal.evidence_quote, scrape),
                }
            )
        )

    if dropped:
        log.warning("%s: dropped %d unverifiable story signal(s)", scrape.domain, dropped)

    return CompanyProfile(
        name=extraction.name,
        domain=scrape.domain,
        sector=extraction.sector,
        description=extraction.description,
        geography=extraction.geography,
        size_estimate=extraction.size_estimate,
        size_confidence=extraction.size_confidence,
        size_evidence=extraction.size_evidence,
        story_signals=signals,
        pages_scraped=[p.url for p in scrape.pages],
        extracted_chars=scrape.total_chars,
        extraction_quality=scrape.quality(),
    )


__all__ = [
    "ProfileExtraction",
    "build_profile",
    "verify_quote",
    "StorySignalType",
]
