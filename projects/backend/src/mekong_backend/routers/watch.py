"""Watch-officer runs: create, review, approve (publish), reject.

A run is a pending approval task. Approval (shared `publish_watch_run`, also
used by the Telegram bot) atomically claims the run in storage
(`PENDING_APPROVAL -> PUBLISHING`) before posting to Telegram so concurrent
approvals cannot double-post. Officer authorization is required for every
endpoint, including listing, except the read-only public `channel-info`.
Approval also stores an OASIS CAP 1.2 export and a SHA-256 hash-chained audit
record (`/audit-chain` re-verifies the whole chain). The chain head is read and
the new link persisted atomically (`repo.publish_agent_run_audited`) so
concurrent approvals cannot fork it. Published CAP alerts are also served
publicly (read-only) under `/api/v1/cap/` as an Atom index plus per-alert XML.

`target="exercise"` approvals are officer rehearsals: CAP status="Exercise",
posted only to TELEGRAM_DEMO_CHANNEL_ID (503 when unset, never the public
channel) and left out of the public Atom feed.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, FastAPI, HTTPException, Request, Response
from mekong_shared.audit import (
    GENESIS_HASH,
    ApprovalAuditRecord,
    build_approval_audit,
    verify_audit_chain,
)
from mekong_shared.cap import build_cap_atom_feed
from mekong_shared.logging_utils import log_event
from mekong_shared.models import AgentRun, AgentRunStatus
from mekong_shared.telemetry import emit_watch_publish_failed
from mekong_bot.dispatcher import AUDIO_PERFORMER, audio_title, audio_upload
from mekong_shared.watch import (
    pick_watch_commune,
    publish_watch_run,
    resolve_watch_audio,
    run_watch,
)
from pydantic import BaseModel, Field

from ..officer_auth import OfficerIdentity, resolve_officer_identity
from ..problems import problem
from .officer import _channel_publisher

log = logging.getLogger("mekongpulse.backend")

router = APIRouter(prefix="/api/v1/watch", tags=["watch"])
# Public, read-only CAP 1.2 distribution (no officer auth): published runs only.
cap_router = APIRouter(prefix="/api/v1/cap", tags=["cap"])

MAX_EDIT_CHARS = 3500
EMPTY_KHMER_ERROR = "the Khmer draft is empty"  # matches publish_watch_run
AUDIO_FOLLOWUP_TIMEOUT_S = 10.0
# Upper bound on published runs scanned for the audit chain head / verification.
AUDIT_SCAN_LIMIT = 1000
CAP_FEED_LIMIT = 25
CHANNEL_INFO_TTL_S = 300.0
CHANNEL_INFO_FAILURE_TTL_S = 30.0
CHANNEL_LOOKUP_TIMEOUT_S = 3.0


class WatchRequest(BaseModel):
    commune_code: str | None = Field(default=None, max_length=10)


class ApproveRequest(BaseModel):
    khmer_text: str | None = Field(default=None, max_length=MAX_EDIT_CHARS)
    english_text: str | None = Field(default=None, max_length=MAX_EDIT_CHARS)
    target: Literal["public", "exercise"] = "public"


async def _require_officer(request: Request) -> OfficerIdentity:
    settings = request.app.state.settings
    identity = await resolve_officer_identity(
        settings,
        request.headers,
        firebase_verifier=getattr(request.app.state, "firebase_verifier", None),
    )
    if identity is None:
        raise HTTPException(status_code=401, detail="officer session required")
    return identity


def _chain_time(run: AgentRun) -> datetime:
    return run.approved_at or run.published_at or run.created_at


async def _audited_runs(repo) -> list[AgentRun]:
    """Published runs carrying an audit hash, oldest approval first."""
    runs = await repo.list_agent_runs(
        status=AgentRunStatus.PUBLISHED.value, limit=AUDIT_SCAN_LIMIT
    )
    # Same (time, id) tie-break as `publish_agent_run_audited` picks the head with.
    return sorted((r for r in runs if r.audit_hash), key=lambda r: (_chain_time(r), r.id))


def _audit_record(run: AgentRun) -> ApprovalAuditRecord:
    """Rebuild the stored audit record from the run (hashes recomputed, not trusted)."""
    rebuilt = build_approval_audit(
        run_id=run.id,
        commune_code=run.commune_code,
        tier=run.current_tier.value,
        approved_by=run.approved_by or "",
        approved_at=_chain_time(run),
        draft_khmer=run.draft_khmer,
        evidence_hash=run.evidence_hash or GENESIS_HASH,
        prev_hash=run.prev_audit_hash or GENESIS_HASH,
        cap_xml=run.cap_xml,
        exercise=run.exercise,
    )
    # Keep the stored record hash so verify_audit_chain detects any field drift.
    return rebuilt.model_copy(update={"record_hash": run.audit_hash})


async def _send_audio_followup(app: FastAPI, run: AgentRun, channel: str | None = None) -> None:
    """Best-effort Khmer voice note after the text post; bounded and non-fatal.

    Runs as a background task (takes the app, not the request) so approval
    returns as soon as the text post is stored. On success the run is stamped
    with `audio_sent_at`. Without an explicit `channel`, exercise runs go to the
    demo channel only, never the public one.
    """
    settings = app.state.settings
    if channel is None:
        channel = (
            settings.telegram_demo_channel_id
            if run.exercise
            else settings.telegram_broadcast_channel_id
        )
    telegram_app = getattr(app.state, "telegram_app", None)
    pipeline = app.state.pipeline
    if telegram_app is None or not channel:
        return
    started = time.monotonic()

    async def send() -> bool:
        audio = await resolve_watch_audio(pipeline, run, timeout=2.0)
        if audio is None:
            return False
        name = run.commune_name_en or run.commune_code
        await telegram_app.bot.send_audio(
            chat_id=channel,
            audio=audio_upload(audio, run.commune_code),
            caption=f"🔊 Voice bulletin · {name} · សារជាសំឡេង",
            title=audio_title(run.commune_code, run.commune_name_kh, run.commune_name_en),
            performer=AUDIO_PERFORMER,
        )
        return True

    try:
        sent = await asyncio.wait_for(send(), timeout=AUDIO_FOLLOWUP_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 - the text post already succeeded
        log_event(log, "WATCH_AUDIO_FOLLOWUP_FAILED", run_id=run.id, error=type(exc).__name__)
        return
    if not sent:
        log_event(log, "WATCH_AUDIO_FOLLOWUP_SKIPPED", run_id=run.id, commune=run.commune_code)
        return
    sent_at = datetime.now(timezone.utc)
    try:
        await app.state.repo.mark_agent_run_audio_sent(run.id, sent_at)
    except Exception as exc:  # noqa: BLE001 - the voice note itself was delivered
        log_event(log, "WATCH_AUDIO_STAMP_FAILED", run_id=run.id, error=type(exc).__name__)
    log_event(
        log,
        "WATCH_AUDIO_FOLLOWUP_SENT",
        run_id=run.id,
        commune=run.commune_code,
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )


@router.get("/runs")
async def list_runs(request: Request, status: str | None = None, limit: int = 20) -> dict:
    await _require_officer(request)
    runs = await request.app.state.repo.list_agent_runs(
        status=status, limit=max(1, min(limit, 50))
    )
    return {"runs": [run.model_dump(mode="json") for run in runs]}


@router.get("/runs/{run_id}")
async def get_run(request: Request, run_id: str) -> dict:
    await _require_officer(request)
    run = await request.app.state.repo.get_agent_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="watch run not found")
    return {"run": run.model_dump(mode="json")}


@router.post("/runs")
async def create_run(request: Request, body: WatchRequest) -> dict:
    await _require_officer(request)
    pipeline = request.app.state.pipeline
    code = (body.commune_code or "").strip() or await pick_watch_commune(pipeline)
    run = await run_watch(pipeline, code, trigger="manual")
    return {"run": run.model_dump(mode="json")}


@router.post("/runs/{run_id}/approve")
async def approve_run(
    request: Request, run_id: str, body: ApproveRequest, background_tasks: BackgroundTasks
) -> dict:
    identity = await _require_officer(request)
    trace_id = getattr(request.state, "trace_id", None)
    settings = request.app.state.settings
    exercise = body.target == "exercise"
    public_channel = (settings.telegram_broadcast_channel_id or "").strip()
    channel = (
        (settings.telegram_demo_channel_id or "").strip()
        if exercise
        else public_channel
    )
    if exercise and channel and public_channel and channel == public_channel:
        return problem(
            422,
            "Exercise channel matches public channel",
            "TELEGRAM_DEMO_CHANNEL_ID must be distinct from TELEGRAM_BROADCAST_CHANNEL_ID.",
            type_suffix="exercise-channel-misconfigured",
            trace_id=trace_id,
        )
    publisher = _channel_publisher(request, channel or "")
    if publisher is None:
        # Request errors (404/409/422) win over the missing-channel 503.
        existing: AgentRun | None = await request.app.state.repo.get_agent_run(run_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="watch run not found")
        if existing.status is not AgentRunStatus.PENDING_APPROVAL:
            raise HTTPException(status_code=409, detail=f"run is already {existing.status.value}")
        if not (body.khmer_text or existing.draft_khmer).strip():
            raise HTTPException(status_code=422, detail=EMPTY_KHMER_ERROR)
        if exercise:
            return problem(
                503,
                "Exercise channel is not configured",
                "Set TELEGRAM_BOT_TOKEN and TELEGRAM_DEMO_CHANNEL_ID to approve exercise runs.",
                type_suffix="exercise-channel-not-configured",
                trace_id=trace_id,
            )
        return problem(
            503,
            "Telegram channel not configured",
            "Set TELEGRAM_BOT_TOKEN and TELEGRAM_BROADCAST_CHANNEL_ID to publish watch runs.",
            type_suffix="telegram-not-configured",
            trace_id=trace_id,
        )

    outcome = await publish_watch_run(
        request.app.state.pipeline,
        run_id,
        approved_by=identity.label,
        publisher=publisher,
        khmer_text=body.khmer_text,
        english_text=body.english_text,
        on_publish_failed=lambda r, d: emit_watch_publish_failed(r.id, r.commune_code, d[:200]),
        exercise=exercise,
    )
    if outcome.run is None:
        raise HTTPException(status_code=404, detail="watch run not found")
    if outcome.already_status:
        raise HTTPException(status_code=409, detail=outcome.error)
    if outcome.error == EMPTY_KHMER_ERROR:
        raise HTTPException(status_code=422, detail=outcome.error)
    if not outcome.ok:
        return problem(
            502,
            "Channel publish failed",
            outcome.error or "Telegram rejected the post",
            type_suffix="publish-failed",
            trace_id=trace_id,
        )
    background_tasks.add_task(_send_audio_followup, request.app, outcome.run, channel)
    return {"run": outcome.run.model_dump(mode="json")}


@router.post("/runs/{run_id}/reject")
async def reject_run(request: Request, run_id: str) -> dict:
    identity = await _require_officer(request)
    repo = request.app.state.repo
    run: AgentRun | None = await repo.get_agent_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="watch run not found")
    if run.status is not AgentRunStatus.PENDING_APPROVAL:
        raise HTTPException(status_code=409, detail=f"run is already {run.status.value}")
    rejected = run.model_copy(
        update={
            "status": AgentRunStatus.REJECTED,
            "rejected_at": datetime.now(timezone.utc),
            "approved_by": identity.label,
        }
    )
    await repo.update_agent_run(rejected)
    log_event(
        log,
        "WATCH_RUN_REJECTED",
        run_id=run.id,
        commune=run.commune_code,
        approved_by=identity.label,
    )
    return {"run": rejected.model_dump(mode="json")}


@router.get("/runs/{run_id}/cap.xml")
async def get_run_cap(request: Request, run_id: str) -> Response:
    await _require_officer(request)
    run: AgentRun | None = await request.app.state.repo.get_agent_run(run_id)
    if run is None or not run.cap_xml:
        raise HTTPException(status_code=404, detail="CAP alert not found")
    return Response(
        content=run.cap_xml,
        media_type="application/xml",
        headers={
            "X-CAP-Valid": "true" if run.cap_valid else "false",
            "Content-Disposition": f'inline; filename="{run.cap_identifier or run.id}.xml"',
        },
    )


@router.get("/audit-chain")
async def get_audit_chain(request: Request) -> dict:
    await _require_officer(request)
    records = [_audit_record(run) for run in await _audited_runs(request.app.state.repo)]
    valid, errors = verify_audit_chain(records)
    return {
        "valid": valid,
        "errors": errors,
        "count": len(records),
        "records": [r.model_dump(mode="json") for r in records],
    }


async def _discover_channel(telegram_app, channel: str) -> dict | None:
    """Public username / invite link / title for a channel via Bot API getChat."""

    async def get_chat(chat_id: str):
        return await asyncio.wait_for(
            telegram_app.bot.get_chat(chat_id=chat_id), timeout=CHANNEL_LOOKUP_TIMEOUT_S
        )

    try:
        chat = await get_chat(channel)
    except Exception as exc:  # noqa: BLE001 - join metadata is optional
        # Telegram UIs show channel ids without the Bot API "-100" prefix.
        if not channel.isdigit():
            log_event(log, "WATCH_CHANNEL_LOOKUP_FAILED", error=type(exc).__name__)
            return None
        try:
            chat = await get_chat(f"-100{channel}")
        except Exception as exc2:  # noqa: BLE001
            log_event(log, "WATCH_CHANNEL_LOOKUP_FAILED", error=type(exc2).__name__)
            return None
    return {
        "username": getattr(chat, "username", None),
        "invite_link": getattr(chat, "invite_link", None),
        "title": getattr(chat, "title", None),
    }


@router.get("/channel-info")
async def channel_info(request: Request) -> dict:
    """Public join metadata only (no tokens): powers the judge-phone QR.

    Numeric channel ids have no public handle, so the join link / label are
    discovered once via getChat and cached (5 min, 30 s after a failure).
    """
    settings = request.app.state.settings
    channel = (settings.telegram_broadcast_channel_id or "").strip()
    join_url = settings.telegram_channel_invite_url
    channel_label = channel if channel.startswith("@") else None
    if not join_url and channel.startswith("@"):
        join_url = f"https://t.me/{channel.lstrip('@')}"

    if channel and (not join_url or not channel_label):
        state = request.app.state
        cache: dict[str, tuple[float, dict]] = getattr(state, "_channel_info_cache", None) or {}
        state._channel_info_cache = cache
        cached = cache.get(channel)
        now = time.monotonic()
        if cached is not None and cached[0] > now:
            discovered = cached[1]
        else:
            discovered = {}
            telegram_app = getattr(state, "telegram_app", None)
            info = await _discover_channel(telegram_app, channel) if telegram_app else None
            if info:
                if info["username"]:
                    discovered = {
                        "join_url": f"https://t.me/{info['username']}",
                        "channel_label": f"@{info['username']}",
                    }
                elif info["invite_link"]:
                    discovered = {"join_url": info["invite_link"], "channel_label": info["title"]}
                elif info["title"]:
                    discovered = {"channel_label": info["title"]}
            ttl = CHANNEL_INFO_TTL_S if info else CHANNEL_INFO_FAILURE_TTL_S
            cache[channel] = (now + ttl, discovered)
        join_url = join_url or discovered.get("join_url")
        channel_label = channel_label or discovered.get("channel_label")

    return {
        "configured": bool(channel),
        "channel_label": channel_label,
        "join_url": join_url,
        "exercise_channel_configured": bool((settings.telegram_demo_channel_id or "").strip()),
    }


def _public_base_url(request: Request) -> str:
    settings = request.app.state.settings
    return (getattr(settings, "public_base_url", None) or str(request.base_url)).rstrip("/")


@cap_router.get("/feed.xml")
async def cap_feed(request: Request) -> Response:
    """Public Atom 1.0 index of officer-approved CAP 1.2 alerts."""
    runs = await request.app.state.repo.list_agent_runs(
        status=AgentRunStatus.PUBLISHED.value, limit=CAP_FEED_LIMIT
    )
    base_url = _public_base_url(request)
    xml = build_cap_atom_feed(
        [run for run in runs if not run.exercise],  # rehearsals stay off the public feed
        base_url=base_url,
        feed_url=f"{base_url}/api/v1/cap/feed.xml",
        web_base_url=request.app.state.settings.web_base_url,
    )
    return Response(content=xml, media_type="application/atom+xml; charset=utf-8")


@cap_router.get("/{identifier}.xml")
async def cap_alert(request: Request, identifier: str) -> Response:
    """Public CAP 1.2 XML of one published alert (never pending drafts)."""
    run = await request.app.state.repo.get_agent_run_by_cap_identifier(identifier)
    if run is not None and (run.status is not AgentRunStatus.PUBLISHED or not run.cap_xml):
        run = None
    if run is None:
        raise HTTPException(status_code=404, detail="CAP alert not found")
    return Response(
        content=run.cap_xml,
        media_type="application/cap+xml; charset=utf-8",
        headers={"X-CAP-Valid": "true" if run.cap_valid else "false"},
    )
