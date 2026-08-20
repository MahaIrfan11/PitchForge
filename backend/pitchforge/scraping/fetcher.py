"""Polite, bounded website scraping.

Design notes:
- robots.txt is honoured by default (`PITCHFORGE_RESPECT_ROBOTS=false` to disable
  for a site you own).
- We do not crawl. We fetch the homepage, score its internal links against a list
  of paths that actually carry PR signal, and fetch the best handful.
- Extraction uses trafilatura, which strips nav/boilerplate. If a site is
  JS-only we get near-zero characters back — that is detected and surfaced as
  LOW_DATA rather than papered over.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura
from selectolax.parser import HTMLParser

from ..config import get_settings

log = logging.getLogger(__name__)

# Path fragments worth fetching, best first. The score is the tuple index
# reversed, so `/press` beats `/blog`.
PRIORITY_PATHS: list[tuple[str, int]] = [
    ("press", 100),
    ("news", 95),
    ("media", 88),
    ("newsroom", 95),
    ("about", 80),
    ("about-us", 80),
    ("our-story", 70),
    ("company", 65),
    ("team", 60),
    ("careers", 55),
    ("jobs", 55),
    ("blog", 45),
    ("insights", 40),
    ("investors", 50),
    ("announcements", 90),
]

# Never worth the request.
SKIP_PATTERNS = (
    "/privacy",
    "/terms",
    "/cookie",
    "/legal",
    "/login",
    "/signin",
    "/sign-in",
    "/cart",
    "/checkout",
    "/support",
    "/help",
    "/pricing",
    ".pdf",
    ".zip",
    ".jpg",
    ".png",
    ".svg",
    ".mp4",
    "mailto:",
    "tel:",
)


@dataclass
class Page:
    url: str
    text: str
    title: str | None = None

    @property
    def chars(self) -> int:
        return len(self.text)


@dataclass
class ScrapeResult:
    root_url: str
    domain: str
    pages: list[Page] = field(default_factory=list)
    robots_blocked: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def total_chars(self) -> int:
        return sum(p.chars for p in self.pages)

    def combined_text(self, max_chars: int = 60_000) -> str:
        """Text for the LLM, page-delimited so quotes can be traced to a URL.

        <title> is included since trafilatura strips it from the body, and it's
        usually where a company states its own name.
        """
        chunks: list[str] = []
        budget = max_chars
        for page in self.pages:
            if budget <= 0:
                break
            body = page.text[:budget]
            budget -= len(body)
            title = (page.title or "").replace('"', "'")
            chunks.append(f'<page url="{page.url}" title="{title}">\n{body}\n</page>')
        return "\n\n".join(chunks)

    def quality(self) -> str:
        s = get_settings()
        if self.total_chars < s.min_chars_for_profile:
            return "low"
        if self.total_chars < s.thin_chars_threshold:
            return "thin"
        return "ok"


def normalise_domain(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _same_site(link: str, domain: str) -> bool:
    host = urlparse(link).netloc.lower()
    if not host:
        return True  # relative link
    host = host[4:] if host.startswith("www.") else host
    return host == domain or host.endswith("." + domain)


def score_link(url: str, anchor_text: str) -> int:
    """Higher is more worth fetching. Zero or less means skip."""
    lowered = url.lower()
    if any(pat in lowered for pat in SKIP_PATTERNS):
        return -1

    path = urlparse(lowered).path.strip("/")
    if not path:
        return -1  # homepage, already have it

    score = 0
    for fragment, weight in PRIORITY_PATHS:
        if fragment in path:
            score = max(score, weight)
    for fragment, weight in PRIORITY_PATHS:
        if fragment in anchor_text.lower():
            score = max(score, weight - 15)

    # Deep paths are usually individual articles, not hub pages.
    depth = path.count("/")
    score -= depth * 8
    return score


class SiteScraper:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self.settings = get_settings()
        self._client = client
        self._owns_client = client is None

    async def __aenter__(self) -> SiteScraper:
        if self._client is None:
            self._client = httpx.AsyncClient(
                follow_redirects=True,
                timeout=self.settings.fetch_timeout_s,
                headers={"User-Agent": self.settings.user_agent},
            )
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()

    @property
    def client(self) -> httpx.AsyncClient:
        assert self._client is not None, "use SiteScraper as an async context manager"
        return self._client

    # ------------------------------------------------------------------
    async def _load_robots(self, root: str) -> RobotFileParser | None:
        if not self.settings.respect_robots:
            return None
        parsed = urlparse(root)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        rp = RobotFileParser()
        try:
            resp = await self.client.get(robots_url)
            if resp.status_code >= 400:
                rp.parse([])  # no robots.txt == allow all
            else:
                rp.parse(resp.text.splitlines())
        except httpx.HTTPError:
            rp.parse([])
        return rp

    def _allowed(self, rp: RobotFileParser | None, url: str) -> bool:
        if rp is None:
            return True
        try:
            return rp.can_fetch(self.settings.user_agent, url)
        except Exception:  # noqa: BLE001 - malformed robots shouldn't block work
            return True

    async def _fetch_text(self, url: str) -> Page | None:
        try:
            resp = await self.client.get(url)
        except httpx.HTTPError as exc:
            log.debug("fetch failed %s: %s", url, exc)
            return None
        if resp.status_code >= 400:
            return None
        ctype = resp.headers.get("content-type", "")
        if "html" not in ctype and ctype:
            return None

        html = resp.text
        text = trafilatura.extract(
            html,
            include_comments=False,
            include_tables=True,
            favor_recall=True,
            url=url,
        )
        if not text:
            # trafilatura bailed; fall back to raw visible text so a sparse
            # but real page isn't thrown away entirely.
            try:
                text = HTMLParser(html).body.text(separator=" ", strip=True)  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                text = ""
        title = None
        try:
            node = HTMLParser(html).css_first("title")
            title = node.text(strip=True) if node else None
        except Exception:  # noqa: BLE001
            pass
        text = (text or "").strip()
        if not text:
            return None
        return Page(url=str(resp.url), text=text, title=title)

    def _discover(self, html: str, base_url: str, domain: str, limit: int) -> list[str]:
        try:
            tree = HTMLParser(html)
        except Exception:  # noqa: BLE001
            return []

        candidates: dict[str, int] = {}
        for node in tree.css("a[href]"):
            href = node.attributes.get("href") or ""
            if not href or href.startswith("#"):
                continue
            absolute = urljoin(base_url, href).split("#")[0].rstrip("/")
            if not absolute.startswith(("http://", "https://")):
                continue
            if not _same_site(absolute, domain):
                continue
            score = score_link(absolute, node.text(strip=True) or "")
            if score <= 0:
                continue
            candidates[absolute] = max(candidates.get(absolute, 0), score)

        ranked = sorted(candidates.items(), key=lambda kv: kv[1], reverse=True)
        return [url for url, _ in ranked[:limit]]

    # ------------------------------------------------------------------
    async def scrape(self, url: str, max_pages: int | None = None) -> ScrapeResult:
        max_pages = max_pages or self.settings.max_pages
        domain = normalise_domain(url)
        result = ScrapeResult(root_url=url, domain=domain)

        rp = await self._load_robots(url)
        if not self._allowed(rp, url):
            result.robots_blocked.append(url)
            result.errors.append("robots.txt disallows the homepage")
            return result

        try:
            resp = await self.client.get(url)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            result.errors.append(f"homepage fetch failed: {exc}")
            return result

        home_html = resp.text
        home = await self._fetch_text(str(resp.url))
        if home:
            result.pages.append(home)

        links = self._discover(home_html, str(resp.url), domain, limit=max_pages * 2)
        allowed = [ln for ln in links if self._allowed(rp, ln)]
        result.robots_blocked.extend(ln for ln in links if ln not in allowed)

        to_fetch = [ln for ln in allowed if ln != str(resp.url).rstrip("/")][
            : max_pages - len(result.pages)
        ]
        if to_fetch:
            pages = await asyncio.gather(
                *(self._fetch_text(ln) for ln in to_fetch), return_exceptions=True
            )
            for link, page in zip(to_fetch, pages):
                if isinstance(page, Exception):
                    result.errors.append(f"{link}: {page}")
                elif page is not None:
                    result.pages.append(page)

        return result


async def scrape_site(url: str, max_pages: int | None = None) -> ScrapeResult:
    async with SiteScraper() as scraper:
        return await scraper.scrape(url, max_pages=max_pages)
