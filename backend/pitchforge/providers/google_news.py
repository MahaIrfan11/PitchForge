"""Google News RSS — keyless, better than GDELT on very recent and local items.

Used as a second opinion on coverage. Note that item <link> values are
news.google.com redirect URLs, so the real outlet has to come from the
<source url="..."> attribute rather than the link.
"""

from __future__ import annotations

import logging
from datetime import timezone
from urllib.parse import quote_plus, urlparse
from xml.etree import ElementTree

import httpx
from dateutil import parser as date_parser

from ..config import get_settings
from ..models import Article
from .base import ProviderError
from .outlets import classify_outlet

log = logging.getLogger(__name__)

RSS_URL = "https://news.google.com/rss/search"


class GoogleNewsProvider:
    name = "google_news"

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        hl: str | None = None,
        gl: str | None = None,
    ) -> None:
        self.settings = get_settings()
        self._client = client
        # Locale matters more than it looks. Searching a UK energy company with
        # US settings returns Michigan local papers and US market-report spam.
        self.hl = hl or self.settings.google_news_language
        self.gl = gl or self.settings.google_news_country

    async def search(self, query: str, *, max_records: int = 50) -> list[Article]:
        settings = self.settings
        url = (
            f"{RSS_URL}?q={quote_plus(query)}"
            f"&hl={self.hl}-{self.gl}&gl={self.gl}&ceid={self.gl}:{self.hl}"
        )

        client = self._client
        owns = client is None
        if client is None:
            client = httpx.AsyncClient(
                timeout=settings.coverage_timeout_s,
                headers={"User-Agent": settings.user_agent},
                follow_redirects=True,
            )
        try:
            resp = await client.get(url)
            resp.raise_for_status()
            body = resp.text
        except httpx.HTTPError as exc:
            raise ProviderError(f"google news request failed: {exc}") from exc
        finally:
            if owns:
                await client.aclose()

        try:
            root = ElementTree.fromstring(body)
        except ElementTree.ParseError as exc:
            raise ProviderError(f"google news rss parse failed: {exc}") from exc

        articles: list[Article] = []
        for item in root.iterfind(".//item"):
            if len(articles) >= max_records:
                break
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if not title or not link:
                continue

            source_el = item.find("source")
            domain = ""
            if source_el is not None:
                src_url = source_el.get("url") or ""
                domain = urlparse(src_url).netloc.lower()
            if domain.startswith("www."):
                domain = domain[4:]
            if not domain:
                # Google appends " - Outlet Name" to titles; not a domain, skip
                # tiering rather than guess one.
                domain = "unknown"

            published = None
            raw_date = item.findtext("pubDate")
            if raw_date:
                try:
                    published = date_parser.parse(raw_date)
                    if published.tzinfo is None:
                        published = published.replace(tzinfo=timezone.utc)
                except (ValueError, OverflowError):
                    published = None

            articles.append(
                Article(
                    title=title,
                    url=link,
                    domain=domain,
                    outlet_tier=classify_outlet(domain),
                    published=published,
                    language=self.hl,
                    provider=self.name,
                )
            )
        return articles
