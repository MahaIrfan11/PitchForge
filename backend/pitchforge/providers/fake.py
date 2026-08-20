"""Offline providers so the whole pipeline is testable and demoable with no network."""

from __future__ import annotations

from datetime import timedelta

from ..models import Article, utcnow
from .base import ProviderError
from .outlets import classify_outlet


class FakeCoverageProvider:
    """Returns canned articles keyed by the query; unmatched queries return [] (no press).

    `responses` maps a key to (title, domain, days_ago) rows. By default a key matches
    if it's a substring of the query; `exact=True` requires a full match — needed to
    simulate "loose query hits, refined query doesn't" since refined contains loose.
    """

    def __init__(
        self,
        responses: dict[str, list[tuple[str, str, int]]] | None = None,
        *,
        fail: bool = False,
        exact: bool = False,
        name: str = "fake",
    ) -> None:
        self.responses = responses or {}
        self.fail = fail
        self.exact = exact
        # Overridable so tests can run two providers side by side with distinct names
        # (providers_failed is keyed by name).
        self.name = name
        self.calls: list[str] = []

    async def search(self, query: str, *, max_records: int = 75) -> list[Article]:
        self.calls.append(query)
        if self.fail:
            raise ProviderError("fake provider configured to fail")

        lowered = query.lower()
        out: list[Article] = []
        for key, rows in self.responses.items():
            matched = key.lower() == lowered if self.exact else key.lower() in lowered
            if matched:
                for title, domain, days_ago in rows:
                    out.append(
                        Article(
                            title=title,
                            url=f"https://{domain}/{abs(hash(title)) % 100000}",
                            domain=domain,
                            outlet_tier=classify_outlet(domain),
                            published=utcnow() - timedelta(days=days_ago),
                            language="en",
                            provider=self.name,
                        )
                    )
        return out[:max_records]
