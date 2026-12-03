"""Watch-officer runs: evidence check -> deterministic draft -> human approval.

A run never publishes. It produces a bilingual status draft plus the agent's
tool trace and rationale; an officer approves or rejects it in the console or
in Telegram. The deterministic draft is the source of truth, so a provider
outage still leaves an actionable approval task. `publish_watch_run` is the one
approval path (web console and Telegram): atomic claim, channel post, frozen-
tier CAP 1.2 export and hash-chained audit record.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from .adk_agent import AdvisorCall, AdvisorUnavailable, StepLLM, answer_detailed
from .adk_tools import (
    TELEGRAM_MESSAGE_LIMIT,
    AdvisorToolContext,
    AdvisorTools,
    ChannelPublisher,
)
from .agronomy import AgriDecisionEngine
from .audit import build_approval_audit, compute_evidence_hash
from .bulletin import format_bilingual_broadcast
from .cap import build_cap_alert_xml, validate_cap_xml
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

    async def narrate() -> tuple[str, list[AdvisorCall], str | None]:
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
        except Exception as exc:  # noqa: BLE001 - the deterministic draft stays reviewable
            detail = str(exc) if isinstance(exc, AdvisorUnavailable) else type(exc).__name__
            error = detail[:500]
            log_event(log, "WATCH_AGENT_UNAVAILABLE", commune=commune_code, error=error)
            return (
                "Agent narration unavailable; review the deterministic draft below.",
                [],
                error,
            )
        return outcome.text, outcome.calls, None

    # Narration (Gemini) and voice prep (TTS) are independent: run them together.
    (rationale, calls, error), audio = await asyncio.gather(
        narrate(), _prepare_voice_note(pipeline, commune_code)
    )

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


# ---- approval / publish -------------------------------------------------------


@dataclass(frozen=True)
class WatchPublishOutcome:
    """Result of `publish_watch_run`; callers map it to HTTP or Telegram replies."""

    ok: bool
    run: AgentRun | None
    error: str | None = None
    already_status: str | None = None


async def resolve_watch_audio(
    pipeline: Pipeline, run: AgentRun, *, timeout: float = 2.0
) -> bytes | str | None:
    """Voice-note payload with zero LLM calls: stored URI, public URL, then cache probe.

    Returns audio bytes, an ``https://`` URL Telegram can fetch, or None.
    """
    store = pipeline.audio_store
    if run.audio_uri and store is not None:
        return await store.get(run.audio_uri)
    if run.audio_url and run.audio_url.startswith("https://"):
        return run.audio_url
    ref = await cached_voice_note(pipeline, run.commune_code, timeout=timeout)
    if ref is not None and store is not None:
        return await store.get(ref.uri)
    return None


async def _frozen_risk(
    pipeline: Pipeline, run: AgentRun, commune: Commune | None, now: datetime
) -> CommuneRisk | None:
    """Stored risk pinned to the tier the officer approved (`run.current_tier`).

    The risk table can move between draft and approval; the CAP severity must
    match the approved Khmer text, so drift is logged and overridden. A missing
    row (e.g. table cleared) yields a minimal record so CAP still emits.
    """
    risk = await pipeline.repo.get_commune_risk(run.commune_code)
    if risk is None:
        if commune is None:
            return None
        return CommuneRisk(
            commune_code=commune.code,
            commune_name_kh=commune.name_kh,
            commune_name_en=commune.name_en,
            province=commune.province_en,
            tier=run.current_tier,
            score=0,
            updated_at=now,
        )
    if risk.tier != run.current_tier:
        log_event(
            log,
            "WATCH_CAP_TIER_DRIFT",
            run_id=run.id,
            commune=run.commune_code,
            approved_tier=run.current_tier.value,
            stored_tier=risk.tier.value,
        )
        risk = risk.model_copy(update={"tier": run.current_tier})
    return risk


async def _build_cap(
    pipeline: Pipeline,
    run: AgentRun,
    commune: Commune | None,
    risk: CommuneRisk | None,
    khmer: str,
    english: str,
    approved_by: str,
    now: datetime,
    exercise: bool = False,
) -> tuple[str | None, bool | None, str | None]:
    """CAP 1.2 XML for an approved run; (None, None, None) when it cannot be built."""
    if commune is None or risk is None:
        return None, None, None
    try:
        directives = AgriDecisionEngine().evaluate(
            risk.tier,
            None,
            lead_time_hours=risk.lead_time_hours,
            forecast_tier=risk.forecast_tier,
            forecast_lead_days=risk.forecast_lead_days,
        )
        xml = build_cap_alert_xml(
            commune,
            risk,
            directives,
            khmer,
            english or None,
            audio_url=run.audio_url,
            status="Exercise" if exercise else "Actual",
            approved_by=approved_by,
            sent_at=now,
        )
    except Exception as exc:  # noqa: BLE001 - CAP export never blocks a published post
        log_event(log, "WATCH_CAP_BUILD_FAILED", run_id=run.id, error=str(exc)[:200])
        return None, None, None
    result = validate_cap_xml(xml)
    return xml, result.valid, result.identifier


def _publish_error(result: object) -> str | None:
    if isinstance(result, dict) and result.get("status") != "error" and "error" not in result:
        return None
    payload = result if isinstance(result, dict) else {}
    return str(payload.get("detail") or payload.get("error") or "Telegram rejected the post")


async def publish_watch_run(
    pipeline: Pipeline,
    run_id: str,
    *,
    approved_by: str,
    publisher: ChannelPublisher,
    khmer_text: str | None = None,
    english_text: str | None = None,
    on_publish_failed: Callable[[AgentRun, str], None] | None = None,
    exercise: bool = False,
) -> WatchPublishOutcome:
    """Approve one pending run: claim, post, CAP export, audited persist.

    The `PENDING_APPROVAL -> PUBLISHING` claim is an atomic compare-and-swap,
    so concurrent approvals (console + Telegram) can never double-post. The
    audit-chain head is read and the new link persisted under one lock.
    """
    repo = pipeline.repo
    run = await repo.get_agent_run(run_id)
    if run is None:
        return WatchPublishOutcome(ok=False, run=None, error="watch run not found")
    if run.status is not AgentRunStatus.PENDING_APPROVAL:
        status = run.status.value
        return WatchPublishOutcome(
            ok=False, run=run, already_status=status, error=f"run is already {status}"
        )

    khmer = (khmer_text or run.draft_khmer).strip()
    english = (english_text or run.draft_english or "").strip()
    if not khmer:
        return WatchPublishOutcome(ok=False, run=run, error="the Khmer draft is empty")
    if exercise:
        prefix = (
            "🧪 **EXERCISE / សមយុទ្ធ** — Drill only, not a real flood alert / "
            "សមយុទ្ធប៉ុណ្ណោះ មិនមែនជាការព្រមានពិតទេ\n\n"
        )
        body = format_bilingual_broadcast(
            khmer, english or None, limit=TELEGRAM_MESSAGE_LIMIT - len(prefix)
        )
        text = prefix + body
    else:
        text = format_bilingual_broadcast(khmer, english or None, limit=TELEGRAM_MESSAGE_LIMIT)

    claimed = await repo.claim_agent_run_for_publish(run_id)
    if claimed is None:
        latest = await repo.get_agent_run(run_id)
        status = latest.status.value if latest else "claimed"
        return WatchPublishOutcome(
            ok=False, run=latest, already_status=status, error=f"run is already {status}"
        )

    try:
        result = await publisher(text)
    except Exception as exc:  # noqa: BLE001 - a failed post is recorded, not raised
        result = {"status": "error", "detail": str(exc)[:200]}
    detail = _publish_error(result)
    if detail is not None:
        failed = claimed.model_copy(
            update={
                "status": AgentRunStatus.FAILED,
                "approved_by": approved_by,
                "error": detail[:500],
            }
        )
        await repo.update_agent_run(failed)
        if on_publish_failed is not None:
            on_publish_failed(claimed, detail[:200])
        log_event(log, "WATCH_PUBLISH_FAILED", run_id=claimed.id, error=detail[:200])
        return WatchPublishOutcome(ok=False, run=failed, error=detail)

    now = datetime.now(timezone.utc)
    # The post is live: lookup failures may only drop the CAP export, never the record.
    commune: Commune | None = None
    risk: CommuneRisk | None = None
    try:
        commune = pipeline.gazetteer.get(claimed.commune_code) or await repo.get_commune(
            claimed.commune_code
        )
        risk = await _frozen_risk(pipeline, claimed, commune, now)
    except Exception as exc:  # noqa: BLE001
        log_event(log, "WATCH_CAP_BUILD_FAILED", run_id=claimed.id, error=str(exc)[:200])
    cap_xml, cap_valid, cap_identifier = await _build_cap(
        pipeline, claimed, commune, risk, khmer, english, approved_by, now, exercise
    )
    evidence_hash = claimed.evidence_hash or compute_evidence_hash(
        claimed.commune_code, risk, tool_calls=claimed.tool_calls
    )
    message_id = result.get("message_id") if isinstance(result, dict) else None

    def finalize(prev_hash: str) -> AgentRun:
        # Stamped under the audit lock so chain order (approved_at, id) == link order.
        approved_at = max(now, datetime.now(timezone.utc))
        audit = build_approval_audit(
            run_id=claimed.id,
            commune_code=claimed.commune_code,
            tier=claimed.current_tier.value,
            approved_by=approved_by,
            approved_at=approved_at,
            draft_khmer=khmer,
            evidence_hash=evidence_hash,
            prev_hash=prev_hash,
            cap_xml=cap_xml,
            exercise=exercise,
        )
        return claimed.model_copy(
            update={
                "status": AgentRunStatus.PUBLISHED,
                "draft_khmer": khmer,
                "draft_english": english or None,
                "approved_at": approved_at,
                "approved_by": approved_by,
                "published_at": approved_at,
                "published_message_id": message_id,
                "published_text": text,
                "error": None,
                "cap_xml": cap_xml,
                "cap_valid": cap_valid,
                "cap_identifier": cap_identifier,
                "evidence_hash": evidence_hash,
                "prev_audit_hash": prev_hash,
                "audit_hash": audit.record_hash,
                "exercise": exercise,
            }
        )

    try:
        published = await repo.publish_agent_run_audited(claimed, finalize)
    except Exception as exc:  # noqa: BLE001 - the post is live; never leave it PUBLISHING
        log_event(log, "WATCH_AUDIT_PERSIST_FAILED", run_id=claimed.id, error=str(exc)[:200])
        fallback_published = claimed.model_copy(
            update={
                "status": AgentRunStatus.PUBLISHED,
                "draft_khmer": khmer,
                "draft_english": english or None,
                "approved_at": now,
                "approved_by": approved_by,
                "published_at": now,
                "published_message_id": message_id,
                "published_text": text,
                "error": f"audit_persist_failed: {exc}"[:500],
                "exercise": exercise,
            }
        )
        try:
            await repo.update_agent_run(fallback_published)
        except Exception as update_exc:  # noqa: BLE001 - must not mask the live post
            log_event(
                log,
                "WATCH_FALLBACK_PERSIST_FAILED",
                run_id=claimed.id,
                error=str(update_exc)[:200],
            )
        # ok=True: the message already went to Telegram; a retry would double-post.
        return WatchPublishOutcome(ok=True, run=fallback_published)
    log_event(
        log,
        "WATCH_RUN_PUBLISHED",
        run_id=claimed.id,
        commune=claimed.commune_code,
        approved_by=approved_by,
        message_id=published.published_message_id,
        cap_valid=cap_valid,
        audit_hash=(published.audit_hash or "")[:12],
        exercise=exercise,
    )
    return WatchPublishOutcome(ok=True, run=published)
