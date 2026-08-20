"""Offline fallback extractor — runs the pipeline with no API key (tests, CI, demos).

Deliberately conservative: returns "unknown" rather than guessing. Every quote
emitted is verbatim from the page, so it passes the same `verify_quote` gate.
"""

from __future__ import annotations

import re
from typing import TypeVar

from pydantic import BaseModel

from ..llm import LLMError
from ..models import SizeEstimate, SizeEvidence, StorySignal, StorySignalType

T = TypeVar("T", bound=BaseModel)

_PAGE_RE = re.compile(r'<page url="([^"]*)" title="([^"]*)">\n(.*?)\n</page>', re.DOTALL)
_DOMAIN_RE = re.compile(r"text scraped from ([^\s,]+)")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")

# Order matters: first match wins. Named relationships come before generic verbs so
# "partnered with X, launching this autumn" scores as PARTNERSHIP, not PRODUCT_LAUNCH.
_SIGNAL_PATTERNS: list[tuple[StorySignalType, re.Pattern[str]]] = [
    (
        StorySignalType.FUNDING,
        re.compile(
            r"\b(raised|raising|secured|closed|series\s+[a-d]\b|seed round|pre-seed|"
            r"funding round|investment of|backed by|led the round|venture funding)\b",
            re.I,
        ),
    ),
    (
        StorySignalType.PARTNERSHIP,
        re.compile(
            r"\b(partner(?:ed|ing|ship)? with|teamed up with|collaboration with|"
            r"signed (?:a|an) (?:deal|agreement|contract) with|joint venture)\b",
            re.I,
        ),
    ),
    (
        StorySignalType.EXPANSION,
        re.compile(
            r"\b(expand(?:ed|ing|s)?\s+(?:into|to)|opened (?:a|our|its) (?:new )?office|"
            r"new (?:office|site|facility|warehouse|branch)|entering the .{0,25} market)\b",
            re.I,
        ),
    ),
    (
        StorySignalType.PRODUCT_LAUNCH,
        # Requires an object after the verb; "launching this autumn" alone is just a tease.
        re.compile(
            r"\b(?:launch(?:ed|es|ing)?|unveil(?:ed|s|ing)?|introduc(?:ed|es|ing)|"
            r"roll(?:ed|ing) out)\b[^.]{0,80}?\b"
            r"(?:platform|product|service|app|tool|system|range|solution|software|"
            r"version|edition|suite|os\s*\d)\b"
            r"|\b(?:now available|beta release|general availability)\b",
            re.I,
        ),
    ),
    (
        StorySignalType.GROWTH,
        re.compile(
            r"\b(grew|growth of|revenue (?:up|grew|doubled|tripled)|doubled|tripled|"
            r"\d{2,3}%\s+(?:growth|increase|year[- ]on[- ]year)|record (?:year|revenue))\b",
            re.I,
        ),
    ),
    (
        StorySignalType.AWARD,
        # Must be an award *event*, not standing marketing copy like "award-winning credit card".
        re.compile(
            r"\b(?:won (?:the|a|an)|winner of|(?:was |were |has been )?awarded|"
            r"shortlisted (?:for|as|in)|(?:a |as a )?finalist (?:for|in|at)|"
            r"named (?:one of|in) the|certified b corp)\b",
            re.I,
        ),
    ),
    (
        StorySignalType.HIRE,
        # Requires a person moving into/out of a named role; bare "appointment" matches booking systems too.
        re.compile(
            r"\b(?:appoint(?:ed|s)|appointment of)\s+(?:[A-Z][a-z]+|its|our|a |an |new\b)"
            r"|\bjoins?\s+(?:us|the (?:team|board)|as\s+(?:its|our|the|new|chief|head|"
            r"managing|director))"
            r"|\bnew\s+(?:ceo|cto|cfo|coo|cmo|managing director|head of|chair(?:man|woman)?)\b"
            r"|\bhired as\b"
            r"|\bwelcomes?\s+[A-Z][a-z]+\s+.{0,30}\bas\b"
            r"|\b(?:steps?|stepping|to step) down as\b",
        ),
    ),
]

# Markdown-style table rows (pricing grids, disclosure tables) match keyword patterns but aren't prose.
_NOT_PROSE = re.compile(r"^\s*\||\|\s*$|\|.*\|")

_SECTOR_HINTS: list[tuple[str, tuple[str, ...]]] = [
    ("fintech", ("payment", "fintech", "banking", "lending", "invoice", "open banking")),
    ("insurtech", ("insurance", "underwriting", "claims", "broker")),
    ("healthtech", ("clinic", "patient", "healthcare", "medical", "nhs", "diagnostic")),
    ("legal services", ("solicitor", "legal", "law firm", "litigation", "conveyanc")),
    ("construction", ("construction", "roofing", "builder", "contractor", "scaffold")),
    ("logistics", ("logistics", "freight", "haulage", "warehous", "supply chain", "courier")),
    ("renewable energy", ("solar", "renewable", "wind farm", "net zero", "heat pump", "ev charg")),
    ("food and drink", ("brewery", "distillery", "restaurant", "food", "bakery", "coffee")),
    ("recruitment", ("recruitment", "staffing", "talent acquisition", "headhunt")),
    ("marketing services", ("marketing agency", "seo", "brand agency", "advertising", "creative agency")),
    ("manufacturing", ("manufactur", "factory", "precision engineering", "cnc", "fabricat")),
    ("property", ("property", "estate agent", "lettings", "real estate", "proptech")),
    ("education", ("school", "learning", "edtech", "training provider", "curriculum")),
    ("cybersecurity", ("cyber", "penetration testing", "threat detection", "infosec")),
    ("B2B SaaS", ("saas", "platform for teams", "dashboard", "api", "workflow automation")),
]

# Company sites write headcount both ways: "38 engineers" and "fourteen solicitors".
_WORD_NUMBERS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}
_STAFF_NOUNS = (
    r"people|employees|staff|specialists|engineers|consultants|solicitors|"
    r"lawyers|technicians|designers|developers|advisers|advisors"
)
_NUM = r"([0-9][0-9,]{0,5}|" + "|".join(_WORD_NUMBERS) + r")"

_HEADCOUNT_RE = re.compile(
    rf"\b(?:team of|staff of|employs|workforce of|over|more than)\s+{_NUM}\s*"
    rf"(?:\+)?\s*(?:{_STAFF_NOUNS})\b",
    re.I,
)
_HEADCOUNT_ALT_RE = re.compile(
    rf"\b{_NUM}\s*(?:\+)?\s*(?:employees|staff members|{_STAFF_NOUNS}\s+and support staff)\b",
    re.I,
)


def _to_int(token: str) -> int | None:
    token = token.strip().lower().replace(",", "")
    if token.isdigit():
        return int(token)
    return _WORD_NUMBERS.get(token)
_FOUNDED_RE = re.compile(r"\b(?:founded|established|since|est\.)\s*(?:in\s*)?(19[5-9]\d|20[0-4]\d)\b", re.I)
_FUNDING_STAGE_RE = re.compile(r"\b(pre-seed|seed|series\s+[a-e]|bootstrapped|venture[- ]backed)\b", re.I)
_DATE_IN_TEXT_RE = re.compile(
    r"\b((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4}|"
    r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4}|"
    r"\b20[12]\d)\b",
    re.I,
)


def _sentences(text: str) -> list[str]:
    out = []
    for chunk in _SENTENCE_RE.split(text):
        chunk = chunk.strip()
        if not (40 <= len(chunk) <= 400):
            continue
        if _NOT_PROSE.search(chunk):
            continue
        # Mostly punctuation, figures or nav furniture — not a claim.
        letters = sum(c.isalpha() or c.isspace() for c in chunk)
        if letters / len(chunk) < 0.75:
            continue
        out.append(chunk)
    return out


def _guess_size(text: str) -> tuple[SizeEstimate, float, SizeEvidence]:
    evidence = SizeEvidence()
    lowered = text.lower()

    match = _HEADCOUNT_RE.search(text) or _HEADCOUNT_ALT_RE.search(text)
    if match:
        evidence.headcount_mentioned = _to_int(match.group(1))

    founded = _FOUNDED_RE.search(text)
    if founded:
        evidence.founded_year = int(founded.group(1))

    stage = _FUNDING_STAGE_RE.search(text)
    if stage:
        evidence.funding_stage_language = stage.group(1).lower()

    roles = len(re.findall(r"\b(apply now|view (?:role|vacancy)|open (?:role|position))\b", lowered))
    if roles:
        evidence.open_roles = roles

    n = evidence.headcount_mentioned
    if n is not None:
        evidence.notes = f"headcount stated on site: {n}"
        if n < 10:
            return SizeEstimate.MICRO, 0.8, evidence
        if n < 50:
            return SizeEstimate.SMALL, 0.8, evidence
        if n < 250:
            return SizeEstimate.MEDIUM, 0.8, evidence
        return SizeEstimate.LARGE, 0.8, evidence

    if any(k in lowered for k in ("global leader", "offices worldwide", "fortune 500", "listed on the")):
        evidence.notes = "positions itself as a large/global organisation"
        return SizeEstimate.LARGE, 0.35, evidence
    if stage and stage.group(1).lower() in {"pre-seed", "seed"}:
        evidence.notes = "early-stage funding language"
        return SizeEstimate.MICRO, 0.4, evidence

    evidence.notes = "no headcount or scale signal found on the scraped pages"
    return SizeEstimate.UNKNOWN, 0.15, evidence


def _guess_sector(text: str) -> str:
    """Requires 2+ keyword hits — a single mention (e.g. "public liability insurance"
    on a plumber's page) isn't enough to claim a sector."""
    lowered = text.lower()
    best, best_hits = "unspecified", 0
    for label, keywords in _SECTOR_HINTS:
        hits = sum(lowered.count(k) for k in keywords)
        if hits > best_hits:
            best, best_hits = label, hits
    return best if best_hits >= 2 else "unspecified"


# Titles come in many shapes:
#   "Octopus Energy: The UK's most awarded energy supplier"   <- colon, no space
#   "Northwind Robotics — Warehouse automation for retailers" <- spaced dash
#   "Cadence Legal | Employment law"                          <- pipe
# The company name is the first segment in all of them.
_TITLE_SPLIT = re.compile(r"\s*[—–|·:]\s*|\s+[-]\s+")

# A title that is a page name, not a company name.
_PAGE_TITLES = (
    "home", "welcome", "loading", "news", "press", "about", "about us",
    "careers", "jobs", "blog", "contact", "insights", "media",
)


def _guess_name(domain: str, titles: list[str]) -> str:
    """Prefer the <title> tag's first segment, falling back to the domain stem.

    A bad name here becomes the press-search phrase; a tagline searched verbatim
    returns zero articles, which reads as "no coverage" and silently biases toward PITCH.
    """
    for title in titles:
        head = _TITLE_SPLIT.split(title.strip())[0].strip(" -–—|:")
        if not (2 <= len(head) <= 40):
            continue  # longer than 40 chars is a tagline, not a name
        if head.lower().rstrip(" .…!?") in _PAGE_TITLES:
            continue
        return head

    host = domain.split(":")[0]
    if re.fullmatch(r"[\d.]+", host):  # bare IP, e.g. a local demo server
        return "Unknown"
    stem = host.split(".")[0].replace("-", " ")
    return stem.title() if stem else "Unknown"


def _find_signals(pages: list[tuple[str, str, str]]) -> list[StorySignal]:
    signals: list[StorySignal] = []
    seen: set[StorySignalType] = set()
    for url, _title, body in pages:
        for sentence in _sentences(body):
            for stype, pattern in _SIGNAL_PATTERNS:
                if stype in seen:
                    continue
                if not pattern.search(sentence):
                    continue
                date_match = _DATE_IN_TEXT_RE.search(sentence)
                signals.append(
                    StorySignal(
                        type=stype,
                        summary=sentence[:200],
                        date_text=date_match.group(1) if date_match else None,
                        evidence_quote=sentence,
                        source_url=url,
                    )
                )
                seen.add(stype)
                break
    return signals[:6]


# --------------------------------------------------------------------------
# Offline hook picking (Task 2)
# --------------------------------------------------------------------------

# Words that appear in every headline and tell us nothing about the topic.
_HEADLINE_NOISE = {
    "the", "and", "for", "with", "from", "that", "this", "will", "has", "have",
    "are", "was", "were", "its", "their", "new", "says", "said", "after",
    "over", "into", "more", "than", "but", "not", "you", "your", "how", "why",
    "what", "when", "who", "top", "best", "first", "week", "year", "years",
    "news", "report", "reports", "amid", "ahead", "could", "would", "may",
}

_ARTICLE_LINE = re.compile(r"^(\d+)\.\s+\[[^\]]*\]\s+(.+?)\s+\([^)]*\)\s*$", re.M)
_SECTOR_LINE = re.compile(r"^Sector:\s*(.+)$", re.M)
_WHAT_THEY_DO_LINE = re.compile(r"^What they do:\s*(.+)$", re.M)
_DEV_LINE = re.compile(r"^\s+- \(([a-z_]+)\)\s+(.+)$", re.M)


def _singular(word: str) -> str:
    """"warehouses" -> "warehouse". Enough stemming for headline matching."""
    if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _topic_words(text: str) -> set[str]:
    """Significant words, lowercased and crudely singularised."""
    words = re.findall(r"[a-z]{4,}", text.lower())
    return {_singular(w) for w in words if w not in _HEADLINE_NOISE}


def _pick_hooks_offline(prompt: str) -> list[dict]:
    """Score each headline by word overlap with what the company does (no API key needed).

    Deliberately strict — requires 2+ shared topic words — since a loose match
    here produces exactly the tenuous hook this stage exists to prevent.
    """
    company_words: set[str] = set()
    for pattern in (_SECTOR_LINE, _WHAT_THEY_DO_LINE):
        match = pattern.search(prompt)
        if match:
            company_words |= _topic_words(match.group(1))
    for _kind, summary in _DEV_LINE.findall(prompt):
        company_words |= _topic_words(summary)

    if not company_words:
        return []

    picks: list[dict] = []
    for number, title in _ARTICLE_LINE.findall(prompt):
        shared = company_words & _topic_words(title)
        if len(shared) < 2:
            continue
        # Always "thin": word overlap can't establish a journalist would actually want this angle.
        strength = "thin"
        topic = ", ".join(sorted(shared)[:3])
        picks.append(
            {
                "article_number": int(number),
                "topic": topic,
                "why_now": f"Recent industry story: {title[:120]}",
                "company_angle": (
                    f"Overlaps with what this company does on: {topic}. "
                    f"(Keyword match — no API key set, so this was not read for meaning.)"
                ),
                "strength": strength,
            }
        )

    return picks[:3]


# --------------------------------------------------------------------------
# Offline pitch writing and criticism (Task 3)
# --------------------------------------------------------------------------

_BRIEF_COMPANY = re.compile(r"^Company:\s*(.+)$", re.M)
_BRIEF_SECTOR = re.compile(r"^Sector:\s*(.+)$", re.M)
_BRIEF_SIGNAL = re.compile(r'^\s+- \([a-z_]+\)(?:\s*\[[^\]]*\])?\s*"(.+)"\s*$', re.M)
_BRIEF_HEADLINE = re.compile(r"^\s+Headline:\s*(.+)$", re.M)
_PITCH_BLOCK = re.compile(r"--- The pitch you have been sent ---\n(.*?)\n\nJudge it\.", re.S)
_PITCH_SUBJECT = re.compile(r"^Subject:\s*(.+)$", re.M)

# The words that get pitches deleted. If the draft leans on these instead of
# facts, the offline critic has something concrete to object to.
_MARKETING_WORDS = (
    "leading", "innovative", "cutting-edge", "world-class", "best-in-class",
    "revolutionary", "game-changing", "passionate", "solutions provider",
    "market-leading", "unrivalled", "seamless",
)

_IS_REVISION = "An editor rejected your previous draft"


def _write_pitch_offline(prompt: str) -> dict:
    """Round one is a generic template (no evidence); round two quotes real evidence
    and the news story. Lets the write/critique/revise loop run with no API key."""
    company = (_BRIEF_COMPANY.search(prompt) or [None, "The company"])[1]
    sector = (_BRIEF_SECTOR.search(prompt) or [None, "their sector"])[1]
    headline = (_BRIEF_HEADLINE.search(prompt) or [None, ""])[1]
    quotes = _BRIEF_SIGNAL.findall(prompt)

    if _IS_REVISION not in prompt:
        # First attempt: generic and unproven, should be rejected by the critic.
        return {
            "subject": f"{company} — a leading voice in {sector}",
            "body": (
                f"{company} is a leading provider of innovative {sector} solutions. "
                f"They have a passionate team and a world-class approach to their "
                f"market. They would be delighted to offer comment for any upcoming "
                f"features you may be working on in this space."
            ),
            "angle": f"{company} is an expert in {sector}.",
            "proof_points": [],
            "target_outlets": ["Trade press"],
        }

    evidence = quotes[0] if quotes else ""
    return {
        "subject": headline[:70] or f"{company} on {sector}",
        "body": (
            f'Following "{headline}", {company} can speak to what is driving it. '
            f"{evidence} "
            f"They can put numbers behind the trend and explain what it means for "
            f"buyers in {sector} over the next quarter."
        ),
        "angle": f"{company} can explain the trend behind: {headline}",
        "proof_points": [evidence] if evidence else [],
        "target_outlets": ["Trade press", "Business desk"],
    }


def _critique_pitch_offline(prompt: str) -> dict:
    """Object to marketing language, missing figures and a missing news link.

    Every objection quotes text actually in the draft — the caller verifies this.
    """
    block_match = _PITCH_BLOCK.search(prompt)
    pitch = block_match.group(1) if block_match else prompt
    subject = (_PITCH_SUBJECT.search(pitch) or [None, ""])[1]
    headline = (_BRIEF_HEADLINE.search(prompt) or [None, ""])[1]

    # Quote from the body rather than the subject line — an objection that
    # quotes "Subject: ..." reads like a parsing artefact even when it is valid.
    body = _PITCH_SUBJECT.sub("", pitch).strip()

    objections: list[dict] = []

    for word in _MARKETING_WORDS:
        found = re.search(rf"[^.]*\b{re.escape(word)}\b[^.]*\.", body, re.I)
        if found:
            objections.append(
                {
                    "problem": (
                        f'"{word}" is marketing language, not a story. This sentence '
                        f"could be sent about any company in the sector."
                    ),
                    "quote": found.group(0).strip(),
                    "fix": "Replace it with a specific, checkable fact from their site.",
                }
            )
            break

    if not re.search(r"\d", pitch):
        first_sentence = re.search(r"[A-Z][^.]{20,200}\.", body)
        if first_sentence:
            objections.append(
                {
                    "problem": "Nothing in this pitch is checkable — there is not a single figure or date.",
                    "quote": first_sentence.group(0).strip(),
                    "fix": "Quote a number or a date from the company's own material.",
                }
            )

    # Is the news story actually referenced?
    headline_words = _topic_words(headline)
    if headline_words and len(headline_words & _topic_words(pitch)) < 2 and subject:
        objections.append(
            {
                "problem": "This does not connect to the news story it is supposed to hang on.",
                "quote": subject.strip(),
                "fix": f'Lead with the story: "{headline}".',
            }
        )

    return {
        "verdict": "revise" if objections else "survives",
        "objections": objections,
        "note": "Offline rule-based critic — no API key set, so this was not read for meaning.",
    }


class HeuristicClient:
    """Implements the `LLMClient` protocol without any network calls."""

    name = "heuristic"

    async def complete_model(
        self, schema: type[T], *, system: str, prompt: str, tool_name: str = "extract"
    ) -> T:
        from ..models import Critique, PitchDraft
        from .hook import HookSelection
        from .profile import ProfileExtraction

        if schema is HookSelection:
            return schema.model_validate({"picks": _pick_hooks_offline(prompt)})
        if schema is PitchDraft:
            return schema.model_validate(_write_pitch_offline(prompt))
        if schema is Critique:
            return schema.model_validate(_critique_pitch_offline(prompt))

        if schema is not ProfileExtraction:
            raise LLMError(
                f"HeuristicClient supports ProfileExtraction, HookSelection, "
                f"PitchDraft and Critique, got {schema.__name__}"
            )

        pages = _PAGE_RE.findall(prompt)
        if not pages:
            pages = [("", "", prompt)]
        all_text = "\n".join(body for _, _, body in pages)

        domain_match = _DOMAIN_RE.search(prompt)
        domain = domain_match.group(1).rstrip(",") if domain_match else "unknown"

        size, confidence, evidence = _guess_size(all_text)
        first_page_body = pages[0][2]
        description = next(
            (s for s in _sentences(first_page_body) if len(s) > 60),
            "No description could be extracted from the site.",
        )[:280]

        return schema.model_validate(
            ProfileExtraction(
                name=_guess_name(domain, [t for _, t, _ in pages]),
                sector=_guess_sector(all_text),
                description=description,
                geography=None,
                size_estimate=size,
                size_confidence=confidence,
                size_evidence=evidence,
                story_signals=_find_signals(pages),
            ).model_dump()
        )
