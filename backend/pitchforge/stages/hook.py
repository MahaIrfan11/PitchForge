"""Stage 2 — find a recent news story this company can credibly comment on.

The flow, top to bottom:

    build_queries()   what to search for, from the company's sector
    fetch_articles()  ask the news providers
    recent_only()     drop anything older than the window
    not_about_them()  drop articles about this company (that's coverage, not a hook)
    drop_noise()      drop press releases and market-report spam
    pick_hooks()      one LLM call: which of these can they speak to, and why
    to_candidates()   validate the picks against the real articles

An empty result is a valid, common answer: a tenuous hook is worse than none.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta

from pydantic import BaseModel, Field

from ..config import get_settings
from ..llm import LLMClient, LLMError
from ..models import (
    Article,
    CompanyProfile,
    HookCandidate,
    HookStrength,
    OutletTier,
    utcnow,
)
from ..providers.base import CoverageProvider, ProviderError, describe_provider_error
from ..providers.gdelt import PLACEHOLDER_SECTORS

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# What the LLM gives back
# --------------------------------------------------------------------------


class HookPick(BaseModel):
    """One article the company could credibly comment on."""

    article_number: int = Field(description="The number of the article in the list shown to you.")
    topic: str = Field(description="What the news is about, in a few words.")
    why_now: str = Field(description="The event, and roughly when it happened.")
    company_angle: str = Field(
        description="Why THIS company can speak to it. Be specific — name the "
        "capability, customer type or development that connects them."
    )
    strength: HookStrength = Field(
        description="strong = obvious credible link. thin = defensible but a reach. "
        "forced = you had to stretch. Say forced when it is forced; those are discarded."
    )


class HookSelection(BaseModel):
    """The articles a company can credibly comment on. Often none."""

    picks: list[HookPick] = Field(
        default_factory=list,
        description="Empty is a correct and common answer. Most companies have no "
        "credible link to this week's news. Do not fill this list to be helpful.",
    )


# --------------------------------------------------------------------------
# Step 1 — what to search for
# --------------------------------------------------------------------------


def build_queries(profile: CompanyProfile) -> list[str]:
    """Two or three searches covering the company's *sector* (not the company itself —
    Task 1 already covers their own press)."""
    sector = (profile.sector or "").strip()
    if sector.lower() in PLACEHOLDER_SECTORS:
        return []  # no sector means no industry to search

    queries = [sector, f"{sector} industry"]

    # Their own story gives a second angle, e.g. funding conditions after a raise.
    for signal in profile.verified_signals[:1]:
        queries.append(f"{sector} {signal.type.value.replace('_', ' ')}")

    return queries[:3]


# --------------------------------------------------------------------------
# Step 2 — ask the providers
# --------------------------------------------------------------------------


async def fetch_articles(
    queries: list[str], providers: list[CoverageProvider]
) -> tuple[list[Article], dict[str, str]]:
    """Run every query against every provider. Returns (articles, errors).

    Sequential on purpose — concurrent requests are what triggered GDELT rate limiting.
    """
    articles: list[Article] = []
    errors: dict[str, str] = {}

    for query in queries:
        for provider in providers:
            try:
                articles.extend(await provider.search(query, max_records=25))
            except (ProviderError, Exception) as exc:  # noqa: BLE001
                errors.setdefault(provider.name, describe_provider_error(exc))
                log.warning("hook search failed on %s for %r: %s", provider.name, query, exc)

    return dedupe(articles), errors


def dedupe(articles: list[Article]) -> list[Article]:
    """Same story from two providers, or two queries, counts once."""
    seen: set[str] = set()
    out: list[Article] = []
    for article in articles:
        key = " ".join(article.title.lower().split())[:80]
        if key in seen:
            continue
        seen.add(key)
        out.append(article)
    return out


# --------------------------------------------------------------------------
# Step 3 and 4 — filters
# --------------------------------------------------------------------------


def recent_only(articles: list[Article], days: int) -> list[Article]:
    """A hook is only a hook if the news is still live. Undated articles are dropped, not kept."""
    cutoff = utcnow() - timedelta(days=days)
    fresh = [a for a in articles if a.published and a.published >= cutoff]
    return sorted(fresh, key=lambda a: a.published, reverse=True)


def not_about_them(articles: list[Article], profile: CompanyProfile) -> list[Article]:
    """Drop articles about this company. That is coverage, not a hook."""
    name = profile.name.lower().strip()
    domain = profile.domain.lower()
    if not name:
        return articles
    return [
        a
        for a in articles
        if name not in a.title.lower() and a.domain != domain
    ]


# Syndicated market-research listings — match any sector keyword, no journalist writes off one.
_REPORT_SPAM = re.compile(
    r"market (?:to reach|size|share|report|outlook|forecast|analysis)"
    r"|\bcagr\b|forecast to 20\d\d|by 20[3-9]\d\b|industry report",
    re.I,
)


def drop_noise(articles: list[Article]) -> list[Article]:
    """Remove things that look like news but cannot carry a pitch: wire (press-release)
    items and syndicated market-research listings."""
    return [
        a
        for a in articles
        if a.outlet_tier != OutletTier.WIRE and not _REPORT_SPAM.search(a.title)
    ]


# --------------------------------------------------------------------------
# Step 5 — one LLM call
# --------------------------------------------------------------------------


SYSTEM = """You match small companies to news stories they could credibly comment on, for a PR agency deciding what to pitch to journalists.

A credible hook means a journalist writing about that story would genuinely want this company's view. It is not enough that the story is in the same industry.

Rules:
1. Most companies have no credible link to this week's news. An empty list is the correct answer far more often than not.
2. Never invent a connection. If you have to explain the link in more than one step, it is forced.
3. Mark a pick "forced" honestly when it is forced — forced picks are discarded, so marking one costs you nothing and mislabelling one wastes a consultant's time.
4. The angle must be specific to this company: name the capability, the customer type, or the development from their own site that connects them. "They work in this sector" is not an angle."""


def format_articles(articles: list[Article]) -> str:
    lines = []
    for number, article in enumerate(articles, start=1):
        when = article.published.strftime("%d %b %Y") if article.published else "no date"
        lines.append(f"{number}. [{when}] {article.title} ({article.domain})")
    return "\n".join(lines)


def format_company(profile: CompanyProfile) -> str:
    lines = [
        f"Company: {profile.name}",
        f"Sector: {profile.sector}",
        f"What they do: {profile.description}",
    ]
    if profile.geography:
        lines.append(f"Based in: {profile.geography}")
    if profile.verified_signals:
        lines.append("Recent developments at the company:")
        for signal in profile.verified_signals:
            lines.append(f"  - ({signal.type.value}) {signal.summary}")
    else:
        lines.append("Recent developments at the company: none found.")
    return "\n".join(lines)


async def pick_hooks(
    profile: CompanyProfile, articles: list[Article], llm: LLMClient
) -> HookSelection:
    prompt = (
        f"{format_company(profile)}\n\n"
        f"Recent news in their industry:\n{format_articles(articles)}\n\n"
        f"Which of these, if any, could {profile.name} credibly comment on? "
        f"Return an empty list if none of them fit."
    )
    return await llm.complete_model(HookSelection, system=SYSTEM, prompt=prompt)


# --------------------------------------------------------------------------
# Step 6 — validate the picks against the real articles
# --------------------------------------------------------------------------


def to_candidates(
    selection: HookSelection, articles: list[Article], max_hooks: int
) -> list[HookCandidate]:
    """Turn picks into hooks, dropping any pointing at a nonexistent/undated article
    or marked forced by the model."""
    now = utcnow()
    hooks: list[HookCandidate] = []

    for pick in selection.picks:
        index = pick.article_number - 1
        if not (0 <= index < len(articles)):
            log.info("dropping hook pointing at article %d, which does not exist", pick.article_number)
            continue
        if pick.strength == HookStrength.FORCED:
            log.info("dropping forced hook: %s", pick.topic)
            continue

        article = articles[index]
        if article.published is None:
            continue

        hooks.append(
            HookCandidate(
                topic=pick.topic,
                why_now=pick.why_now,
                company_angle=pick.company_angle,
                strength=pick.strength,
                source_title=article.title,
                source_url=article.url,
                source_domain=article.domain,
                published=article.published,
                days_old=(now - article.published).days,
            )
        )

    # Strong hooks first, then the most recent.
    hooks.sort(key=lambda h: (h.strength != HookStrength.STRONG, h.days_old))
    return hooks[:max_hooks]


# --------------------------------------------------------------------------
# The whole stage
# --------------------------------------------------------------------------


async def find_hooks(
    profile: CompanyProfile,
    providers: list[CoverageProvider],
    llm: LLMClient,
    *,
    days: int | None = None,
    max_hooks: int | None = None,
) -> tuple[list[HookCandidate], str | None]:
    """Returns (hooks, note). The note explains an empty list."""
    settings = get_settings()
    days = days if days is not None else settings.hook_window_days
    max_hooks = max_hooks if max_hooks is not None else settings.max_hooks

    queries = build_queries(profile)
    if not queries:
        return [], (
            f"No sector could be established for {profile.name}, so there is no "
            f"industry to search for news in."
        )

    articles, errors = await fetch_articles(queries, providers)

    if not articles:
        why = f" ({'; '.join(errors.values())})" if errors else ""
        return [], f"No industry news found for: {', '.join(queries)}{why}"

    fresh = drop_noise(not_about_them(recent_only(articles, days), profile))
    if not fresh:
        return [], (
            f"Found {len(articles)} industry articles but none published in the "
            f"last {days} days that weren't about {profile.name} itself."
        )

    shortlist = fresh[: settings.hook_shortlist_size]
    try:
        selection = await pick_hooks(profile, shortlist, llm)
    except LLMError as exc:
        log.warning("hook selection failed: %s", exc)
        return [], f"Could not evaluate hooks: {exc}"

    hooks = to_candidates(selection, shortlist, max_hooks)
    if not hooks:
        return [], (
            f"Checked {len(shortlist)} recent stories in {profile.sector}; none had a "
            f"credible link to {profile.name}."
        )
    return hooks, None
