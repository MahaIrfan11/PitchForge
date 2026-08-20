"""GDELT DOC 2.0 client — keyless, free, ~3 month rolling window.

https://api.gdeltproject.org/api/v2/doc/doc?query=...&mode=ArtList&format=json

GDELT is unusual in that it returns HTTP 200 with a plain-text error body when a
query is malformed, so the JSON parse is guarded rather than trusted.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

import httpx

from ..config import get_settings
from ..models import Article
from .base import ProviderError
from .outlets import classify_outlet

log = logging.getLogger(__name__)

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"

# GDELT rate-limits hard per IP (429, no queueing), so every request shares one process-wide gate.
_gate = asyncio.Lock()
_last_request_at = 0.0

# After one 429, later queries in the same run would fail too — cool down instead of retrying each one.
_cooling_until = 0.0


async def _wait_turn(min_interval: float) -> None:
    global _last_request_at
    async with _gate:
        gap = min_interval - (time.monotonic() - _last_request_at)
        if gap > 0:
            await asyncio.sleep(gap)
        _last_request_at = time.monotonic()


def _start_cooldown(seconds: float) -> None:
    global _cooling_until
    _cooling_until = time.monotonic() + seconds


def _cooldown_remaining() -> float:
    return max(0.0, _cooling_until - time.monotonic())


def reset_cooldown() -> None:
    """For tests, and for anything that wants to force a retry."""
    global _cooling_until
    _cooling_until = 0.0


def _parse_seendate(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%d%H%M%S", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


class GdeltProvider:
    name = "gdelt"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self.settings = get_settings()
        self._client = client

    async def search(self, query: str, *, max_records: int | None = None) -> list[Article]:
        settings = self.settings

        cooling = _cooldown_remaining()
        if cooling > 0:
            raise ProviderError(
                f"gdelt skipped: rate limited, cooling down for another {cooling:.0f}s"
            )

        params = {
            "query": query,
            "mode": "ArtList",
            "maxrecords": str(max_records or settings.gdelt_max_records),
            "timespan": settings.gdelt_timespan,
            "sort": "DateDesc",
            "format": "json",
        }

        client = self._client
        owns = client is None
        if client is None:
            client = httpx.AsyncClient(
                timeout=settings.coverage_timeout_s,
                headers={"User-Agent": settings.user_agent},
            )
        try:
            resp = None
            for attempt in range(settings.gdelt_max_retries + 1):
                await _wait_turn(settings.gdelt_min_interval_s)
                try:
                    resp = await client.get(GDELT_URL, params=params)
                except httpx.HTTPError as exc:
                    raise ProviderError(f"gdelt request failed: {exc}") from exc

                if resp.status_code != 429:
                    break
                if attempt < settings.gdelt_max_retries:
                    backoff = settings.gdelt_min_interval_s * (attempt + 2)
                    log.warning("gdelt 429, backing off %.0fs then retrying", backoff)
                    await asyncio.sleep(backoff)

            assert resp is not None
            if resp.status_code == 429:
                _start_cooldown(settings.gdelt_cooldown_s)
                raise ProviderError(
                    f"gdelt rate limited (429) after {settings.gdelt_max_retries + 1} "
                    f"attempts — it allows roughly one query every few seconds per IP. "
                    f"Skipping gdelt for the next {settings.gdelt_cooldown_s:.0f}s"
                )
            if resp.status_code >= 400:
                raise ProviderError(f"gdelt returned {resp.status_code}: {resp.text[:200]}")
            body = resp.text.strip()
        finally:
            if owns:
                await client.aclose()

        if not body:
            return []
        if not body.startswith("{"):
            # GDELT's way of saying "your query is bad" or "no results".
            log.debug("gdelt non-json response: %s", body[:200])
            if "no results" in body.lower():
                return []
            raise ProviderError(f"gdelt returned non-JSON: {body[:200]}")

        try:
            payload = resp.json()
        except ValueError as exc:
            raise ProviderError(f"gdelt json decode failed: {exc}") from exc

        articles: list[Article] = []
        for raw in payload.get("articles") or []:
            domain = (raw.get("domain") or "").lower()
            url = raw.get("url") or ""
            if not url:
                continue
            articles.append(
                Article(
                    title=(raw.get("title") or "").strip() or url,
                    url=url,
                    domain=domain,
                    outlet_tier=classify_outlet(domain),
                    published=_parse_seendate(raw.get("seendate")),
                    language=raw.get("language"),
                    provider=self.name,
                )
            )
        return articles


def build_queries(
    name: str, *, sector: str | None = None, geography: str | None = None
) -> tuple[str, str | None]:
    """Return (loose_query, refined_query).

    The loose query (bare company name) over-matches common names ("Apex", "Nova");
    the refined query adds sector/geography. A big gap between them is surfaced
    as `CoverageReport.ambiguous`.
    """
    loose = f'"{name}"'

    context: list[str] = []
    if sector:
        for token in _sector_tokens(sector):
            context.append(f'"{token}"')
    if geography:
        primary = geography.split(",")[0].strip()
        if primary:
            context.append(f'"{primary}"')

    if not context:
        return loose, None

    context = context[:4]
    if len(context) == 1:
        # Space-separated terms are an implicit AND, which is what we want here.
        return loose, f"{loose} {context[0]}"
    return loose, f'{loose} ({" OR ".join(context)})'


_STOPWORDS = {"and", "the", "for", "of", "b2b", "b2c", "saas", "tech", "company"}

# What the extractors return when they could not work out a sector. Searching
# for the word "unspecified" finds nothing, which would make the company look
# like PR whitespace — the direction that costs money.
PLACEHOLDER_SECTORS = {"unspecified", "unknown", "", "n/a", "none"}


def _sector_tokens(sector: str) -> list[str]:
    if sector.strip().lower() in PLACEHOLDER_SECTORS:
        return []
    tokens = [
        t.strip().lower()
        for t in sector.replace("/", " ").replace("-", " ").split()
        if len(t.strip()) > 3
    ]
    return [t for t in tokens if t not in _STOPWORDS][:3]
