"""Stage 1c — has anyone actually written about this company?

Two deliberate choices:
1. Self-published items (on the company's own domain) are filtered out as marketing, not coverage.
2. The refined (sector/geography-constrained) query wins over the loose name query;
   if refined is empty but loose isn't, the report is marked `ambiguous`.
"""

from __future__ import annotations

import asyncio
import logging

from ..models import Article, CompanyProfile, CoverageReport
from ..providers.base import CoverageProvider, ProviderError, describe_provider_error
from ..providers.gdelt import build_queries
from ..providers.outlets import highest_tier

log = logging.getLogger(__name__)


def _dedupe(articles: list[Article]) -> list[Article]:
    """Collapse the same story appearing via several providers/URLs."""
    seen_urls: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
    out: list[Article] = []
    for art in articles:
        url_key = art.url.split("?")[0].rstrip("/").lower()
        title_key = (art.domain, " ".join(art.title.lower().split())[:90])
        if url_key in seen_urls or title_key in seen_keys:
            continue
        seen_urls.add(url_key)
        seen_keys.add(title_key)
        out.append(art)
    return out


def _summarise(
    articles: list[Article],
    *,
    queries: list[str],
    ok: list[str],
    failed: list[str],
    errors: dict[str, str],
    ambiguous: bool,
    filtered: int,
) -> CoverageReport:
    articles = sorted(
        articles,
        key=lambda a: (a.published is not None, a.published),
        reverse=True,
    )
    tier_counts: dict[str, int] = {}
    for art in articles:
        tier_counts[art.outlet_tier.value] = tier_counts.get(art.outlet_tier.value, 0) + 1

    dates = [a.published for a in articles if a.published]
    return CoverageReport(
        article_count=len(articles),
        distinct_outlets=len({a.domain for a in articles if a.domain and a.domain != "unknown"}),
        tier_counts=tier_counts,
        highest_tier=highest_tier([a.outlet_tier for a in articles]),
        most_recent=max(dates) if dates else None,
        articles=articles[:25],
        queries_used=queries,
        providers_ok=ok,
        providers_failed=failed,
        provider_errors=errors,
        checked=bool(ok),
        ambiguous=ambiguous,
        self_published_filtered=filtered,
    )


async def _run(provider: CoverageProvider, query: str) -> tuple[str, list[Article] | Exception]:
    try:
        return provider.name, await provider.search(query)
    except (ProviderError, asyncio.TimeoutError) as exc:
        return provider.name, exc
    except Exception as exc:  # noqa: BLE001 - one bad provider must not kill the run
        return provider.name, exc


async def check_coverage(
    profile: CompanyProfile, providers: list[CoverageProvider]
) -> CoverageReport:
    loose, refined = build_queries(
        profile.name, sector=profile.sector, geography=profile.geography
    )

    queries = [q for q in (refined, loose) if q]
    tasks = [_run(p, q) for q in queries for p in providers]
    results = await asyncio.gather(*tasks)

    by_query: dict[str, list[Article]] = {q: [] for q in queries}
    ok: set[str] = set()
    failed: set[str] = set()
    errors: dict[str, str] = {}
    index = 0
    for query in queries:
        for _ in providers:
            name, outcome = results[index]
            index += 1
            if isinstance(outcome, Exception):
                failed.add(name)
                errors.setdefault(name, describe_provider_error(outcome))
                log.warning("provider %s failed on %r: %s", name, query, outcome)
            else:
                ok.add(name)
                by_query[query].extend(outcome)

    # A provider that answered for one query and failed on another still counts
    # as working; only a provider that never succeeded is a real failure.
    failed -= ok

    refined_hits = by_query.get(refined or "", [])
    loose_hits = by_query.get(loose, [])

    ambiguous = False
    if refined:
        if refined_hits:
            chosen, used = refined_hits, [refined]
        else:
            # Refined found nothing. Loose hits are unreliable — keep them for
            # the human to eyeball, but flag it.
            chosen, used = loose_hits, [refined, loose]
            ambiguous = bool(loose_hits)
    else:
        chosen, used = loose_hits, [loose]

    self_domain = profile.domain.lower()
    before = len(chosen)
    chosen = [
        a
        for a in chosen
        if not (a.domain == self_domain or a.domain.endswith("." + self_domain))
    ]
    filtered = before - len(chosen)

    return _summarise(
        _dedupe(chosen),
        queries=used,
        ok=sorted(ok),
        failed=sorted(failed),
        errors={k: v for k, v in errors.items() if k in failed},
        ambiguous=ambiguous,
        filtered=filtered,
    )
