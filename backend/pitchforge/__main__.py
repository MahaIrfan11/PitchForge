"""CLI: python -m pitchforge qualify https://example.com"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .db import save_run
from .models import LeadRun, VerdictLabel
from .pipeline import qualify, run_pipeline

LABEL_COLOUR = {
    VerdictLabel.PITCH: "\033[92m",
    VerdictLabel.MAYBE: "\033[93m",
    VerdictLabel.SKIP: "\033[90m",
    VerdictLabel.LOW_DATA: "\033[95m",
}
RESET = "\033[0m"


def render(run: LeadRun, *, colour: bool = True) -> str:
    v = run.qualification
    if v is None:
        return f"{run.url}: no verdict ({run.error})"

    tint = LABEL_COLOUR.get(v.label, "") if colour else ""
    end = RESET if colour and tint else ""
    lines = [
        f"{tint}{v.label.value}{end}  {run.url}  ({run.duration_ms} ms)",
        f"  {v.reason}",
    ]

    if v.profile:
        p = v.profile
        lines.append(
            f"  company: {p.name} — {p.sector} — size {p.size_estimate.value} "
            f"(confidence {p.size_confidence:.2f})"
        )
        lines.append(f"  pages scraped: {len(p.pages_scraped)} ({p.extracted_chars} chars, {p.extraction_quality})")

    if v.scores:
        s = v.scores
        lines.append(f"  {s.story_signals} story signal(s) | {s.articles_found} article(s) found")

    if v.coverage:
        c = v.coverage
        lines.append(
            f"  coverage: {c.article_count} article(s), {c.distinct_outlets} outlet(s)"
            + (" [AMBIGUOUS NAME MATCH]" if c.ambiguous else "")
        )
        for art in c.articles[:3]:
            lines.append(f"    - [{art.outlet_tier.value}] {art.title[:90]} ({art.domain})")
        if c.providers_failed:
            lines.append(f"  ! providers failed: {', '.join(c.providers_failed)}")

    if v.evidence:
        lines.append("  evidence:")
        for quote in v.evidence[:4]:
            lines.append(f'    · "{quote[:140]}"')

    if run.hooks:
        lines.append(f"  hooks ({len(run.hooks)}):")
        for hook in run.hooks:
            lines.append(f"    [{hook.strength.value}] {hook.topic} — {hook.days_old}d old")
            lines.append(f"       angle: {hook.company_angle[:130]}")
            lines.append(f"       source: {hook.source_title[:90]} ({hook.source_domain})")
    elif run.hooks_note:
        lines.append(f"  no hooks: {run.hooks_note}")

    if run.pitch:
        p = run.pitch
        if p.final:
            state = "SURVIVED" if p.survived else "NOT SENDABLE"
            lines.append(f"  pitch [{state}] after {p.rounds_used} round(s):")
            lines.append(f"    subject: {p.final.subject}")
            for line in _wrap(p.final.body, width=76):
                lines.append(f"    {line}")
            for point in p.final.proof_points:
                lines.append(f"    · {point[:110]}")
            if p.target_outlets_line():
                lines.append(f"    send to: {p.target_outlets_line()}")
        if p.note:
            lines.append(f"    note: {p.note}")
        for rd in p.rounds:
            if rd.critique.objections:
                lines.append(f"    round {rd.number} — {rd.critique.verdict.value}:")
                for o in rd.critique.objections:
                    lines.append(f"      ✗ {o.problem[:100]}")

    return "\n".join(lines)


def _wrap(text: str, width: int = 76) -> list[str]:
    import textwrap

    return textwrap.wrap(text, width=width) or [""]


async def _run(
    urls: list[str], *, max_pages: int, as_json: bool, store: bool, hooks: bool
) -> int:
    worst = 0
    runner = run_pipeline if hooks else qualify
    for url in urls:
        run = await runner(url, max_pages=max_pages)
        if store:
            save_run(run)
        if as_json:
            print(run.model_dump_json(indent=2))
        else:
            print(render(run, colour=sys.stdout.isatty()))
            print()
        if run.error:
            worst = 1
    return worst


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pitchforge")
    sub = parser.add_subparsers(dest="command", required=True)

    q = sub.add_parser("qualify", help="Qualify one or more company websites.")
    q.add_argument("urls", nargs="+")
    q.add_argument("--max-pages", type=int, default=7)
    q.add_argument("--json", action="store_true", dest="as_json")
    q.add_argument("--no-store", action="store_true")
    q.add_argument(
        "--hooks", action="store_true", help="Also find a timely hook (Task 2)."
    )
    q.add_argument("-v", "--verbose", action="store_true")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    return asyncio.run(
        _run(
            args.urls,
            max_pages=args.max_pages,
            as_json=args.as_json,
            store=not args.no_store,
            hooks=args.hooks,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
