from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..models import Article


class ProviderError(RuntimeError):
    pass


@runtime_checkable
class CoverageProvider(Protocol):
    """Anything that can answer 'who has written about this company?'.

    Task 2 adds a `NewsProvider` alongside this for trend queries. Keeping both
    behind Protocols is what makes swapping GDELT for a paid API a one-file job.
    """

    name: str

    async def search(self, query: str, *, max_records: int = 75) -> list[Article]:
        ...
