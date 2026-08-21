"""Stage 3 — write a pitch, then try to kill it.

    write_pitch()      one LLM call: draft a pitch from the profile and the hook
    critique_pitch()   one LLM call: a skeptical editor tries to shoot it down
    verified_objections()  drop objections that don't quote the actual draft
    run_pitch_loop()   write -> critique -> revise, up to 3 rounds

Both drafts and critiques are kept so a consultant can see what was thrown away.

Two structural guards against the critic drifting toward approving anything:
1. Every objection must quote text that actually appears in the draft.
2. If REVISE/KILL is left with no verified objections, downgrade to SURVIVES.
"""

from __future__ import annotations

import logging

from ..config import get_settings
from ..llm import LLMClient, LLMError
from ..models import (
    CompanyProfile,
    Critique,
    CriticVerdict,
    HookCandidate,
    Objection,
    PitchDraft,
    PitchResult,
    PitchRound,
)
from .profile import verify_quote

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------


WRITER_SYSTEM = """You write PR pitches that go to journalists, on behalf of a small company.

A pitch is not an advert. The journalist does not care about the company; they care about whether there is a story their readers want. Your job is to connect what this company can say to a news story that is already running.

Rules:
1. Every claim must come from the material you are given — the company's own website or the news article. Do not add facts, figures, customers or quotes that are not there.
2. Be specific. "Leading provider of innovative solutions" is why pitches get deleted. Numbers, dates and named things are why they get read.
3. Around 120 words in the body. A journalist decides in ten seconds.
4. The subject line should say what the story is, not what the company is."""


def format_brief(profile: CompanyProfile, hook: HookCandidate) -> str:
    lines = [
        f"Company: {profile.name}",
        f"Sector: {profile.sector}",
        f"What they do: {profile.description}",
    ]
    if profile.geography:
        lines.append(f"Based in: {profile.geography}")

    lines.append("\nWhat their website says (use these, quote them if useful):")
    if profile.verified_signals:
        for signal in profile.verified_signals:
            when = f" [{signal.date_text}]" if signal.date_text else ""
            lines.append(f'  - ({signal.type.value}){when} "{signal.evidence_quote}"')
    else:
        lines.append("  - nothing specific found")

    lines.append(
        f"\nThe news story to hang this on:\n"
        f"  Headline: {hook.source_title}\n"
        f"  Outlet: {hook.source_domain}, published {hook.days_old} day(s) ago\n"
        f"  Why it matters now: {hook.why_now}\n"
        f"  Suggested angle for this company: {hook.company_angle}"
    )
    return "\n".join(lines)


def format_objections(objections: list[Objection]) -> str:
    lines = ["An editor rejected your previous draft. Their objections:"]
    for index, objection in enumerate(objections, start=1):
        lines.append(f'  {index}. {objection.problem}\n     They quoted: "{objection.quote}"'
                     f"\n     Their fix: {objection.fix}")
    lines.append(
        "\nRewrite the pitch so that each objection no longer applies. Do not "
        "simply reword — if they said a claim was unproven, either prove it from "
        "the material or remove it."
    )
    return "\n".join(lines)


async def write_pitch(
    profile: CompanyProfile,
    hook: HookCandidate,
    llm: LLMClient,
    *,
    previous: PitchDraft | None = None,
    objections: list[Objection] | None = None,
) -> PitchDraft:
    prompt = format_brief(profile, hook)
    if previous is not None and objections:
        prompt += (
            f"\n\nYour previous draft:\nSubject: {previous.subject}\n{previous.body}\n\n"
            + format_objections(objections)
        )
    else:
        prompt += "\n\nWrite the pitch."
    return await llm.complete_model(PitchDraft, system=WRITER_SYSTEM, prompt=prompt)


# --------------------------------------------------------------------------
# Attacking
# --------------------------------------------------------------------------


CRITIC_SYSTEM = """You are a skeptical news editor. A PR agency has sent you a pitch. Your job is to find what is wrong with it, not to be encouraging.

Judge it on five things:

1. GENERIC — could this exact pitch be sent about any company in this sector? If yes, it is worthless.
2. UNPROVEN — is every claim backed by something checkable in the supplied material? Adjectives are not proof.
3. STALE — is the news hook actually still live, or is this last month's story?
4. DERIVATIVE — has this angle obviously been covered already?
5. NO READER VALUE — what does a journalist's audience actually gain from this story?

For every problem you raise you must quote the exact text from the pitch that is the problem. Objections that do not quote the pitch are discarded, so a vague complaint achieves nothing.

Verdicts:
- "kill" — the angle itself does not work. Rewriting will not save it.
- "revise" — real problems, but fixable.
- "survives" — you would read this. Say this only when you have no substantive objection; do not soften a bad pitch into a pass.

Most first drafts deserve "revise" or "kill". Approving a weak pitch wastes a journalist's time and the consultant's credibility."""


def format_pitch_for_critic(draft: PitchDraft) -> str:
    lines = [
        f"Subject: {draft.subject}",
        "",
        draft.body,
        "",
        f"Angle: {draft.angle}",
    ]
    if draft.proof_points:
        lines.append("Proof points:")
        lines.extend(f"  - {point}" for point in draft.proof_points)
    if draft.target_outlets:
        lines.append(f"Targets: {', '.join(draft.target_outlets)}")
    return "\n".join(lines)


def draft_text(draft: PitchDraft) -> str:
    """Everything the critic could legitimately quote from."""
    parts = [draft.subject, draft.body, draft.angle, *draft.proof_points, *draft.target_outlets]
    return " ".join(parts)


async def critique_pitch(
    profile: CompanyProfile, hook: HookCandidate, draft: PitchDraft, llm: LLMClient
) -> Critique:
    prompt = (
        f"{format_brief(profile, hook)}\n\n"
        f"--- The pitch you have been sent ---\n{format_pitch_for_critic(draft)}\n\n"
        f"Judge it."
    )
    return await llm.complete_model(Critique, system=CRITIC_SYSTEM, prompt=prompt)


def verified_objections(critique: Critique, draft: PitchDraft) -> Critique:
    """Drop objections whose quote is not in the draft, and downgrade a verdict
    that is left with nothing to stand on."""
    haystack = draft_text(draft)
    kept: list[Objection] = []
    for objection in critique.objections:
        if verify_quote(objection.quote, " ".join(haystack.split()).lower()):
            kept.append(objection)
        else:
            log.info("dropping objection quoting text not in the draft: %r", objection.quote[:60])

    dropped = len(critique.objections) - len(kept)
    if critique.verdict in (CriticVerdict.REVISE, CriticVerdict.KILL) and not kept:
        return critique.model_copy(
            update={
                "verdict": CriticVerdict.SURVIVES,
                "objections": [],
                "note": (
                    f"Critic said {critique.verdict.value} but none of its "
                    f"{len(critique.objections)} objection(s) quoted the actual pitch, "
                    f"so they could not be checked."
                ),
            }
        )

    note = critique.note
    if dropped:
        note = f"{note + ' ' if note else ''}{dropped} objection(s) dropped as unverifiable."
    return critique.model_copy(update={"objections": kept, "note": note})


# --------------------------------------------------------------------------
# The loop
# --------------------------------------------------------------------------


async def run_pitch_loop(
    profile: CompanyProfile,
    hook: HookCandidate,
    llm: LLMClient,
    *,
    max_rounds: int | None = None,
) -> PitchResult:
    max_rounds = max_rounds if max_rounds is not None else get_settings().max_pitch_rounds

    draft: PitchDraft | None = None
    rounds: list[PitchRound] = []
    objections: list[Objection] = []

    for number in range(1, max_rounds + 1):
        try:
            draft = await write_pitch(
                profile, hook, llm, previous=draft, objections=objections
            )
        except LLMError as exc:
            return PitchResult(
                final=draft, survived=False, rounds=rounds, note=f"Writing failed: {exc}"
            )

        try:
            critique = verified_objections(
                await critique_pitch(profile, hook, draft, llm), draft
            )
        except LLMError as exc:
            return PitchResult(
                final=draft,
                survived=False,
                rounds=rounds,
                note=f"Critique failed after round {number}: {exc}",
            )

        rounds.append(PitchRound(number=number, draft=draft, critique=critique))

        if critique.verdict == CriticVerdict.SURVIVES:
            return PitchResult(final=draft, survived=True, rounds=rounds)

        if critique.verdict == CriticVerdict.KILL:
            # The angle itself is wrong; rewriting the words will not save it.
            return PitchResult(
                final=draft,
                survived=False,
                rounds=rounds,
                note=(
                    f"Killed at round {number}: the editor judged the angle itself "
                    f"unworkable, not just the wording. The draft is kept so you can "
                    f"see what was rejected."
                ),
            )

        objections = critique.objections

    return PitchResult(
        final=draft,
        survived=False,
        rounds=rounds,
        note=(
            f"Still not passing after {max_rounds} rounds. The best version is here "
            f"along with every objection it never answered."
        ),
    )
