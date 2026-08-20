#!/usr/bin/env python3
"""Confirm the free providers still behave as expected against live endpoints.

Run this on a machine with open outbound network:

    python scripts/live_check.py

Makes a handful of real requests to GDELT and Google News (no API key needed) and
prints what came back, so a response-shape change is caught here first.
"""

from __future__ import annotations

import asyncio
import sys

from pitchforge.providers.base import ProviderError
from pitchforge.providers.gdelt import GdeltProvider, build_queries
from pitchforge.providers.google_news import GoogleNewsProvider

PROBES = ["Monzo", "Octopus Energy", "Zzzqqxx Nonexistent Ltd"]

# Exact shapes build_queries emits, plus the single-term parenthesised form it
# avoids (earlier suspected of causing rejections; the actual cause was 429
# rate limiting, not query syntax — kept here as a regression probe).
QUERY_SHAPES = [
    ('"Monzo"', "bare name"),
    ('"Monzo" "fintech"', "name + one context term (implicit AND)"),
    ('"Monzo" ("fintech" OR "London")', "name + OR block"),
    ('"Monzo" ("fintech")', "single-term parens — EXPECTED TO FAIL, do not emit this"),
]


async def check_query_shapes() -> int:
    """Confirm which GDELT query forms are actually accepted."""
    print("=== GDELT query shapes ===")
    problems = 0
    for query, label in QUERY_SHAPES:
        expected_to_fail = "EXPECTED TO FAIL" in label
        try:
            articles = await GdeltProvider().search(query)
            status = f"ok, {len(articles)} article(s)"
            if expected_to_fail:
                status += "  <- now ACCEPTED; the parens workaround may be unnecessary"
        except ProviderError as exc:
            status = f"FAILED: {str(exc)[:120]}"
            if not expected_to_fail:
                problems += 1
        print(f"  {query:<40} {label}\n      {status}")
    return problems


async def main() -> int:
    failures = await check_query_shapes()

    for name in PROBES:
        loose, refined = build_queries(name, sector="technology", geography="London")
        print(f"\n=== {name} ===")
        print(f"  loose:   {loose}")
        print(f"  refined: {refined}")

        for provider in (GdeltProvider(), GoogleNewsProvider()):
            try:
                articles = await provider.search(loose)
            except ProviderError as exc:
                print(f"  [{provider.name}] FAILED: {exc}")
                failures += 1
                continue

            print(f"  [{provider.name}] {len(articles)} article(s)")
            for art in articles[:3]:
                stamp = art.published.date().isoformat() if art.published else "no date"
                print(f"      {stamp}  [{art.outlet_tier.value:<8}] {art.domain:<24} {art.title[:60]}")
            if articles and all(a.published is None for a in articles):
                print(f"      ! no dates parsed from {provider.name} — recency scoring will be blind")
                failures += 1

    print("\nOK" if not failures else f"\n{failures} problem(s) found")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
