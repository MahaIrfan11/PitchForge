from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..models import Article


class ProviderError(RuntimeError):
    pass


def describe_provider_error(exc: Exception) -> str:
    """A short, plain-English description of a provider failure.

    This reaches end users (frontend, CLI), so it deliberately drops the
    exception class name and any stack-trace-style detail.
    """
    text = str(exc)
    lower = text.lower()
    if "rate limit" in lower or "429" in lower:
        return "rate-limited by the provider right now — should recover shortly"
    if "timeout" in lower or "timed out" in lower:
        return "timed out"
    return text[:150]


@runtime_checkable
class CoverageProvider(Protocol):
    """Anything that can answer 'who has written about this company?'.

    Task 2 adds a `NewsProvider` alongside this for trend queries. Keeping both
    behind Protocols is what makes swapping GDELT for a paid API a one-file job.
    """

    name: str

    async def search(self, query: str, *, max_records: int = 75) -> list[Article]:
        ...
