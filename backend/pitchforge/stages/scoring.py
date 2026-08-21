"""The verdict rule.

Two numbers, five rules:

    signals  = how many newsworthy things the site says, each backed by a quote
    articles = how much press already exists

    no coverage check        -> LOW_DATA   (we could not look)
    no signals               -> SKIP       (nothing on their own site yet)
    no articles, 2+ signals  -> PITCH      (story, no competition)
    no articles, 1 signal    -> MAYBE
    1-3 articles             -> MAYBE      (some competition)
    4+ articles              -> SKIP       (story already told)

This label is informational, not a gate: the pipeline still looks for a
timely news hook regardless of the label, since a good hook can itself be
the story for a company whose own site has nothing to point to yet.
"""

from __future__ import annotations

from ..config import get_settings
from ..models import (
    CompanyProfile,
    CoverageReport,
    Scores,
    Verdict,
    VerdictLabel,
)


def score(profile: CompanyProfile, report: CoverageReport) -> Scores:
    return Scores(
        story_signals=len(profile.verified_signals),
        articles_found=report.article_count,
    )


def _decide(signals: int, articles: int, max_maybe: int) -> VerdictLabel:
    if signals == 0:
        return VerdictLabel.SKIP
    if articles == 0:
        return VerdictLabel.PITCH if signals >= 2 else VerdictLabel.MAYBE
    if articles <= max_maybe:
        return VerdictLabel.MAYBE
    return VerdictLabel.SKIP


def _reason(profile: CompanyProfile, report: CoverageReport, label: VerdictLabel) -> str:
    n = len(profile.verified_signals)
    kinds = ", ".join(sorted({s.type.value.replace("_", " ") for s in profile.verified_signals}))
    a = report.article_count

    if n == 0:
        return (
            f"Nothing on {profile.name}'s own site describes a specific, checkable "
            f"development — a funding round, an award, a notable hire, a partnership, "
            f"a growth milestone, a product launch — that we could quote and stand "
            f"behind. That's not a judgement that there's no PR angle for them; it "
            f"means one isn't sitting on the page today and would need to be "
            f"developed directly with the client. We still look for a timely news "
            f"hook regardless."
        )

    story = f"{n} story signal{'s' if n != 1 else ''} ({kinds})"
    press = (
        "no press coverage in the last 3 months"
        if a == 0
        else f"{a} article{'s' if a != 1 else ''} across {report.distinct_outlets} outlet"
        f"{'s' if report.distinct_outlets != 1 else ''}"
    )
    if report.ambiguous:
        press += " (name match may be a different company)"

    lead = {
        VerdictLabel.PITCH: "Good pay-on-results target.",
        VerdictLabel.MAYBE: "Worth a look.",
        # Only reached via the over-coverage path below (n == 0 returns above) —
        # a different situation from "nothing to work with": the story already
        # exists, it's just not fresh anymore.
        VerdictLabel.SKIP: "Already well covered — limited room for a fresh angle.",
    }[label]
    return f"{lead} {profile.name}: {story}, {press}."


def build_verdict(profile: CompanyProfile, report: CoverageReport) -> Verdict:
    settings = get_settings()
    evidence = [s.evidence_quote for s in profile.verified_signals]

    # Could not read the site — a scraping failure, not a judgement.
    if profile.extraction_quality == "low":
        return Verdict(
            label=VerdictLabel.LOW_DATA,
            reason=(
                f"Only {profile.extracted_chars} characters of readable text could be "
                f"extracted from {profile.domain} (likely a JavaScript-rendered site or a "
                f"blocked crawl). Not enough to judge — this is a scraping failure, not a "
                f"verdict on the company."
            ),
            profile=profile,
            coverage=report,
        )

    # A dead provider looks like "no press", which wrongly pushes toward PITCH — refuse instead.
    if not report.checked:
        why = "; ".join(f"{k}: {v}" for k, v in report.provider_errors.items())
        return Verdict(
            label=VerdictLabel.LOW_DATA,
            reason=(
                f"Could not check media coverage for {profile.name} — every provider "
                f"failed ({why or 'no providers configured'}). Zero articles here means "
                f"'we could not look', not 'nobody has written about them'."
            ),
            profile=profile,
            coverage=report,
            evidence=evidence,
        )

    scores = score(profile, report)
    label = _decide(scores.story_signals, scores.articles_found, settings.max_articles_for_maybe)

    caveat = ""
    if report.providers_failed:
        if label == VerdictLabel.PITCH and scores.articles_found == 0:
            label = VerdictLabel.MAYBE
            caveat = (
                f" Downgraded from PITCH: {', '.join(report.providers_failed)} failed, so "
                f"'no coverage' rests on {', '.join(report.providers_ok)} alone."
            )
        else:
            caveat = f" Note: {', '.join(report.providers_failed)} failed; coverage may be undercounted."

    return Verdict(
        label=label,
        reason=_reason(profile, report, label) + caveat,
        scores=scores,
        profile=profile,
        coverage=report,
        evidence=evidence,
    )
