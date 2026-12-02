"""Watch-officer runs: evidence check -> deterministic draft -> human approval.

A run never publishes. It produces a bilingual status draft plus the agent's
tool trace and rationale; an officer approves or rejects it in the console or
in Telegram. The deterministic draft is the source of truth, so a provider
outage still leaves an actionable approval task.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from uuid import uuid4

from .adk_agent import AdvisorCall, AdvisorUnavailable, StepLLM, answer_detailed
from .adk_tools import AdvisorToolContext, AdvisorTools
from .audit import compute_evidence_hash
from .logging_utils import log_event
from .models import AgentRun, AgentRunStatus, AudioRef, Commune, CommuneRisk, RiskTier
from .pipeline import AssessmentUnavailable, CommuneNotFound, Pipeline

log = logging.getLogger("mekongpulse.watch")


SATELLITE_MISMATCH_TRIGGER = "satellite_mismatch"
VOICE_NOTE_PROBE_TIMEOUT_S = 3.0
VOICE_SYNTH_TIMEOUT_S = 20.0


async def cached_voice_note(
    pipeline: Pipeline, commune_code: str, *, timeout: float = VOICE_NOTE_PROBE_TIMEOUT_S
) -> AudioRef | None:
    """Already-synthesized stage-unknown Khmer voice note for a commune, if cached.

    Cache probe only (never synthesizes, never calls Gemini text), bounded by
    `timeout`; any failure is None.
    """
    if pipeline.audio_store is None:
        return None
    try:
        return await asyncio.wait_for(
            pipeline.prepare_commune_audio(commune_code, None, synthesize=False), timeout
        )
    except Exception as exc:  # noqa: BLE001 - audio is optional context
        log_event(log, "WATCH_AUDIO_PROBE_FAILED", commune=commune_code, error=type(exc).__name__)
        return None


async def _prepare_voice_note(pipeline: Pipeline, commune_code: str) -> AudioRef | None:
    """Synthesize (or reuse) the stage-unknown Khmer voice note; failures are non-fatal."""
    try:
        return await asyncio.wait_for(
            pipeline.prepare_commune_audio(commune_code, None, synthesize=True),
            timeout=VOICE_SYNTH_TIMEOUT_S,
        )
    except Exception as exc:  # noqa: BLE001 - audio is optional context
        log_event(log, "WATCH_AUDIO_PREP_FAILED", commune=commune_code, error=type(exc).__name__)
        return None


def _watch_prompt(
    commune: Commune,
    risk: CommuneRisk,
    draft: dict,
    previous_tier: RiskTier | None,
    trigger: str,
) -> str:
    previous = previous_tier.value if previous_tier else "none"
    satellite_note = (
        "This run was flagged because the Gemini radar second opinion saw more water "
        "than the official tier predicts. Call inspect_satellite and tell the officer "
        "whether to raise the tier manually; you cannot change it yourself.\n\n"
        if trigger == SATELLITE_MISMATCH_TRIGGER
        else ""
    )
    return (
        "You are the MekongPulse watch officer. A watch run was triggered for "
        f"commune {commune.code} ({commune.name_en or commune.name_kh}). "
        f"Current risk tier: {risk.tier.value}; previous tier: {previous}; "
        f"lead time: {risk.lead_time_hours if risk.lead_time_hours is not None else 'unknown'} hours.\n\n"
        "Use the tools to verify the evidence pack and the nearest station reading. "
        "Then explain in 3-4 short sentences why an officer should review the draft: "
        "what changed, what it means for this commune, and what action is recommended. "
        "Do not publish, do not invent readings, and do not change the deterministic draft.\n\n"
        f"{satellite_note}"
        f"Deterministic draft (Khmer):\n{draft.get('khmer', '')}\n\n"
        f"Deterministic draft (English):\n{draft.get('english', '')}"
    )


async def pick_watch_commune(pipeline: Pipeline) -> str:
    """Highest-severity commune for a manual run without an explicit code."""
    risks = await pipeline.repo.risk_map()
    if not risks:
        raise AssessmentUnavailable("no commune risk rows available")
    worst = max(risks, key=lambda risk: (risk.tier.severity, risk.score))
    return worst.commune_code


async def run_watch(
    pipeline: Pipeline,
    commune_code: str,
    *,
    trigger: str = "manual",
    previous_tier: RiskTier | None = None,
    llm: StepLLM | None = None,
) -> AgentRun:
    """Build one pending approval task for a commune. Never publishes."""
    commune = pipeline.gazetteer.get(commune_code) or await pipeline.repo.get_commune(commune_code)
    if commune is None:
        raise CommuneNotFound(commune_code)

    risks = {risk.commune_code: risk for risk in await pipeline.repo.risk_map()}
    risk = risks.get(commune_code)
    if risk is None:
        raise AssessmentUnavailable(f"commune {commune_code} has no current risk row")

    tools = AdvisorTools(AdvisorToolContext(pipeline, authorized=False, publisher=None))
    draft = await tools.draft_status_update([commune_code])
    if not str(draft.get("khmer") or "").strip():
        raise AssessmentUnavailable(f"could not build a draft for commune {commune_code}")

    rationale = ""
    calls: list[AdvisorCall] = []
    error: str | None = None
    try:
        outcome = await answer_detailed(
            tools,
            [],
            _watch_prompt(commune, risk, draft, previous_tier, trigger),
            pipeline.settings,
            llm=llm,
            # The prompt already carries the stored risk row and deterministic
            # draft, and the rationale is never published: no reply guard here.
            guard=False,
        )
        rationale = outcome.text
        calls = outcome.calls
    except AdvisorUnavailable as exc:
        # Keep the deterministic draft reviewable even when the provider is down.
        error = str(exc)[:500]
        rationale = "Agent narration unavailable; review the deterministic draft below."
        log_event(log, "WATCH_AGENT_UNAVAILABLE", commune=commune_code, error=error)

    tool_calls = [
        {"name": call.name, "status": call.status, "summary": call.summary}
        for call in calls
    ]
    station = (
        await pipeline.repo.latest_observation(risk.station_id) if risk.station_id else None
    )
    evidence_hash = compute_evidence_hash(
        commune_code, risk, station=station, tool_calls=tool_calls
    )
    audio = await _prepare_voice_note(pipeline, commune_code)

    run = AgentRun(
        id=uuid4().hex,
        commune_code=commune_code,
        commune_name_kh=commune.name_kh,
        commune_name_en=commune.name_en,
        trigger=trigger,
        previous_tier=previous_tier,
        current_tier=risk.tier,
        status=AgentRunStatus.PENDING_APPROVAL,
        rationale=rationale,
        draft_khmer=str(draft["khmer"]).strip(),
        draft_english=str(draft.get("english") or "").strip() or None,
        tool_calls=tool_calls,
        created_at=datetime.now(timezone.utc),
        error=error,
        evidence_hash=evidence_hash,
        audio_url=audio.url if audio is not None else None,
        audio_uri=audio.uri if audio is not None else None,
    )
    await pipeline.repo.add_agent_run(run)
    log_event(
        log,
        "WATCH_RUN_CREATED",
        run_id=run.id,
        commune=commune_code,
        trigger=trigger,
        tier=risk.tier.value,
        tools=len(run.tool_calls),
        agent_ok=error is None,
    )
    return run
