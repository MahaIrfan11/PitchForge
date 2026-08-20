"""Task 1 orchestration: URL in, Verdict out.

Task 2 will extend `qualify()` into a `run_pipeline()` that continues into hook
discovery when the verdict is PITCH or MAYBE. The stage boundaries and the
`on_status` callback are here so that adding those stages — and streaming them
over SSE — does not require restructuring this module.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable

import httpx

from .config import get_settings
from .llm import LLMClient, default_client
from .models import (
    CompanyProfile,
    CoverageReport,
    LeadRun,
    RunStatus,
    PitchResult,
    Verdict,
    VerdictLabel,
    utcnow,
)
from .providers.base import CoverageProvider
from .providers.gdelt import GdeltProvider
from .providers.google_news import GoogleNewsProvider
from .scraping.fetcher import SiteScraper, normalise_domain
from .stages.coverage import check_coverage
from .stages.hook import find_hooks
from .stages.pitch import run_pitch_loop
from .stages.profile import build_profile
from .stages.scoring import build_verdict

log = logging.getLogger(__name__)

StatusHook = Callable[[RunStatus], None] | None


def default_providers(client: httpx.AsyncClient | None = None) -> list[CoverageProvider]:
    providers: list[CoverageProvider] = [GdeltProvider(client)]
    if get_settings().enable_google_news:
        providers.append(GoogleNewsProvider(client))
    return providers


def _low_data_profile(url: str, scrape_errors: list[str], chars: int) -> CompanyProfile:
    from .stages.heuristic import _guess_name

    domain = normalise_domain(url)
    return CompanyProfile(
        name=_guess_name(domain, []),
        domain=domain,
        sector="unknown",
        description="Could not read enough of the site to describe it.",
        extracted_chars=chars,
        extraction_quality="low",
    )


async def qualify(
    url: str,
    *,
    llm: LLMClient | None = None,
    providers: list[CoverageProvider] | None = None,
    max_pages: int | None = None,
    on_status: StatusHook = None,
) -> LeadRun:
    settings = get_settings()
    run = LeadRun(id=uuid.uuid4().hex[:12], url=url)
    started = time.perf_counter()

    def status(new: RunStatus) -> None:
        run.status = new
        if on_status:
            on_status(new)

    llm = llm or default_client()

    try:
        status(RunStatus.SCRAPING)
        async with SiteScraper() as scraper:
            scrape = await scraper.scrape(url, max_pages=max_pages or settings.max_pages)

        if scrape.total_chars < settings.min_chars_for_profile:
            profile = _low_data_profile(url, scrape.errors, scrape.total_chars)
            run.qualification = build_verdict(profile, CoverageReport())
            status(RunStatus.DONE)
            return _finish(run, started)

        status(RunStatus.PROFILING)
        profile = await build_profile(scrape, llm)

        status(RunStatus.CHECKING_COVERAGE)
        providers = providers if providers is not None else default_providers()
        report = await check_coverage(profile, providers)

        status(RunStatus.SCORING)
        run.qualification = build_verdict(profile, report)
        status(RunStatus.DONE)

    except Exception as exc:  # noqa: BLE001 - a failed lead must not kill a batch
        log.exception("qualify failed for %s", url)
        run.error = f"{type(exc).__name__}: {exc}"
        run.qualification = Verdict(
            label=VerdictLabel.LOW_DATA,
            reason=f"Pipeline error while qualifying {url}: {run.error}",
        )
        status(RunStatus.ERROR)

    return _finish(run, started)


def _finish(run: LeadRun, started: float) -> LeadRun:
    run.finished_at = utcnow()
    run.duration_ms = int((time.perf_counter() - started) * 1000)
    return run


async def run_pipeline(
    url: str,
    *,
    llm: LLMClient | None = None,
    providers: list[CoverageProvider] | None = None,
    max_pages: int | None = None,
    on_status: StatusHook = None,
) -> LeadRun:
    """The whole thing: qualify, find a hook, write and stress-test a pitch.

    Each stage gates the next: hooks only searched for PITCH/MAYBE verdicts,
    pitch only written when a hook was found.
    """
    settings = get_settings()
    llm = llm or default_client()
    providers = providers if providers is not None else default_providers()

    run = await qualify(
        url, llm=llm, providers=providers, max_pages=max_pages, on_status=on_status
    )

    verdict = run.qualification
    worth_hooking = {label.strip() for label in settings.hook_labels.split(",")}
    if verdict is None or verdict.label.value not in worth_hooking or verdict.profile is None:
        run.hooks_note = (
            f"Hooks not searched: verdict is {verdict.label.value if verdict else 'missing'}."
            if verdict
            else "Hooks not searched: no verdict."
        )
        return run

    run.status = RunStatus.FINDING_HOOKS
    if on_status:
        on_status(RunStatus.FINDING_HOOKS)

    started = time.perf_counter()
    try:
        run.hooks, run.hooks_note = await find_hooks(verdict.profile, providers, llm)
    except Exception as exc:  # noqa: BLE001 - a failed hook search must not lose the verdict
        log.exception("hook search failed for %s", url)
        run.hooks, run.hooks_note = [], f"Hook search failed: {type(exc).__name__}: {exc}"

    # --- Task 3: write a pitch, if there is something timely to write about --
    if run.hooks:
        run.status = RunStatus.WRITING_PITCH
        if on_status:
            on_status(RunStatus.WRITING_PITCH)
        try:
            run.pitch = await run_pitch_loop(verdict.profile, run.hooks[0], llm)
        except Exception as exc:  # noqa: BLE001 - a failed pitch must not lose the rest
            log.exception("pitch failed for %s", url)
            run.pitch = PitchResult(
                note=f"Pitch generation failed: {type(exc).__name__}: {exc}"
            )
    else:
        run.pitch = PitchResult(
            note="No pitch written: there was no timely hook to build one around."
        )

    run.status = RunStatus.DONE
    if on_status:
        on_status(RunStatus.DONE)
    run.duration_ms = (run.duration_ms or 0) + int((time.perf_counter() - started) * 1000)
    run.finished_at = utcnow()
    return run
