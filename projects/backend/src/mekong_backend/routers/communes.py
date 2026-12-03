"""Commune endpoints: risk map, GPS resolve, search, on-demand assessment,
evidence payloads, and ground-truth field reports."""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Query, Request
from pydantic import BaseModel, Field

from mekong_shared.earth_engine import CommuneSatelliteState
from mekong_shared.evidence import EvidencePayload, build_evidence
from mekong_shared.logging_utils import log_event
from mekong_shared.models import (
    AssessmentResult,
    CommuneRisk,
    CropStage,
    CropType,
    FieldReport,
    FieldReportStatus,
    RiskTier,
)
from mekong_shared.pipeline import CommuneNotFound
from mekong_shared.satellite_inspector import SatelliteOpinion
from mekong_shared.watch import SATELLITE_MISMATCH_TRIGGER

from ..deps import client_ip_for, get_endpoint_limiter, get_task_queue
from ..officer_auth import resolve_officer_identity
from ..problems import problem

log = logging.getLogger("mekongpulse.backend")

router = APIRouter(prefix="/api/v1/communes", tags=["communes"])


class AssessRequest(BaseModel):
    # None = stage unknown: stage-agnostic directives, never a silent RIPENING default.
    crop_stage: CropStage | None = None
    crop_type: CropType = CropType.RICE
    with_audio: bool = False
    force: bool = False


class FieldReportCreate(BaseModel):
    status: FieldReportStatus
    note: str | None = Field(default=None, max_length=1000)
    reporter_label: str | None = Field(default=None, max_length=120)


class FieldReportList(BaseModel):
    reports: list[FieldReport]


class CommuneSummary(BaseModel):
    commune_code: str
    name_kh: str
    name_en: str
    district_en: str | None = None
    province_en: str | None = None
    lat: float | None = None
    lng: float | None = None
    has_boundary: bool = False


@router.get("/risk-map")
async def risk_map(
    request: Request,
    province: str | None = None,
    include_outlook: bool = False,
) -> list[CommuneRisk]:
    repo = request.app.state.repo
    if include_outlook:
        return await repo.risk_map(province, include_outlook=True)
    return await repo.risk_map(province)


@router.get("/resolve")
async def resolve(request: Request, lat: float, lng: float) -> dict:
    """GPS pin -> commune. Outside-basin pins raise a 422 ProblemDetails."""
    gazetteer = request.app.state.pipeline.gazetteer
    resolved = gazetteer.resolve(lat, lng)
    commune = resolved.commune
    return {
        "commune_code": commune.code,
        "name_kh": commune.name_kh,
        "name_en": commune.name_en,
        "district_en": commune.district_en,
        "province_en": commune.province_en,
        "nearest_station_id": commune.nearest_station_id,
        "lat": commune.lat,
        "lng": commune.lng,
        "method": resolved.method,
    }


@router.get("/search")
async def search(
    request: Request,
    q: str = Query(min_length=1, max_length=120),
    limit: int = Query(default=10, ge=1, le=50),
) -> list[CommuneSummary]:
    gazetteer = request.app.state.pipeline.gazetteer
    hits = gazetteer.search(q, limit=limit)
    return [
        CommuneSummary(
            commune_code=c.code,
            name_kh=c.name_kh,
            name_en=c.name_en,
            district_en=c.district_en,
            province_en=c.province_en,
            lat=c.lat,
            lng=c.lng,
            has_boundary=c.has_boundary,
        )
        for c in hits
    ]


@router.post("/{commune_code}/assess")
async def assess(commune_code: str, body: AssessRequest, request: Request) -> AssessmentResult:
    settings = request.app.state.settings
    trace_id = getattr(request.state, "trace_id", None)
    limiter = get_endpoint_limiter(request)
    client_ip = client_ip_for(request)
    assess_limit = getattr(settings, "assess_rate_limit_per_min", 30)
    if not await limiter.allow("commune_assess", client_ip, limit=assess_limit, window_seconds=60):
        log_event(
            log,
            "ASSESSMENT_RATE_LIMITED",
            trace_id=trace_id,
            commune=commune_code,
            client=client_ip,
            with_audio=body.with_audio,
        )
        return problem(
            429,
            "Too many assessment requests",
            "Rate limit exceeded for commune assessments; please try again shortly.",
            type_suffix="rate-limited",
            trace_id=trace_id,
            headers={"Retry-After": "60"},
        )
    if body.with_audio:
        audio_limit = getattr(settings, "assess_audio_rate_limit_per_min", 10)
        if not await limiter.allow(
            "commune_assess_audio", client_ip, limit=audio_limit, window_seconds=60
        ):
            log_event(
                log,
                "ASSESSMENT_RATE_LIMITED",
                trace_id=trace_id,
                commune=commune_code,
                client=client_ip,
                with_audio=True,
            )
            return problem(
                429,
                "Too many audio assessment requests",
                "Rate limit exceeded for audio briefings; please try again shortly.",
                type_suffix="rate-limited",
                trace_id=trace_id,
                headers={"Retry-After": "60"},
            )
    if body.force:
        identity = await resolve_officer_identity(
            settings,
            request.headers,
            firebase_verifier=getattr(request.app.state, "firebase_verifier", None),
        )
        if identity is None:
            return problem(
                403,
                "Officer authorization required",
                "Sign in on the assistant page to regenerate the cached briefing.",
                type_suffix="officer-auth-required",
                trace_id=trace_id,
            )
    pipeline = request.app.state.pipeline
    result = await pipeline.assess_commune(
        commune_code,
        body.crop_stage,
        with_audio=body.with_audio,
        force_audio=body.force,
        crop_type=body.crop_type,
    )
    log_event(
        log,
        "ASSESSMENT_GENERATED",
        trace_id=getattr(request.state, "trace_id", None),
        commune=commune_code,
        tier=result.risk_tier.value,
        directive=result.directive,
        crop_type=body.crop_type.value,
        crop_stage=body.crop_stage.value if body.crop_stage is not None else None,
        forced=body.force,
    )
    return result


@router.get("/{commune_code}/evidence")
async def evidence(commune_code: str, request: Request) -> EvidencePayload:
    """Deterministic provenance for the commune's current risk (no field reports here)."""
    pipeline = request.app.state.pipeline
    payload = await build_evidence(pipeline, commune_code)
    log_event(
        log,
        "EVIDENCE_BUILT",
        trace_id=getattr(request.state, "trace_id", None),
        commune=commune_code,
        tier=payload.risk_tier.value,
        confidence=payload.confidence,
    )
    return payload


@router.post("/{commune_code}/reports", status_code=201)
async def create_field_report(
    commune_code: str, body: FieldReportCreate, request: Request
) -> FieldReport:
    """Ground truth from officials: did water reach the fields in this commune?"""
    settings = request.app.state.settings
    trace_id = getattr(request.state, "trace_id", None)
    identity = await resolve_officer_identity(
        settings,
        request.headers,
        firebase_verifier=getattr(request.app.state, "firebase_verifier", None),
    )
    if identity is None:
        limiter = get_endpoint_limiter(request)
        client_ip = client_ip_for(request)
        limit = getattr(settings, "field_report_rate_limit_per_min", 5)
        if not await limiter.allow("field_report", client_ip, limit=limit, window_seconds=60):
            log_event(
                log,
                "FIELD_REPORT_RATE_LIMITED",
                trace_id=trace_id,
                commune=commune_code,
                client=client_ip,
            )
            return problem(
                429,
                "Too many field reports",
                "Rate limit exceeded for field report submissions; please wait before submitting again.",
                type_suffix="rate-limited",
                trace_id=trace_id,
                headers={"Retry-After": "60"},
            )
        if await limiter.check_and_mark_duplicate(
            commune_code=commune_code,
            client_ip=client_ip,
            status=body.status.value,
            note=body.note,
        ):
            log_event(
                log,
                "FIELD_REPORT_DUPLICATE",
                trace_id=trace_id,
                commune=commune_code,
                client=client_ip,
            )
            return problem(
                429,
                "Duplicate field report",
                "An identical field report was recently submitted for this commune.",
                type_suffix="duplicate-report",
                trace_id=trace_id,
            )

    repo = request.app.state.repo
    commune = await repo.get_commune(commune_code)
    if commune is None:
        raise CommuneNotFound(commune_code)
    report = FieldReport(
        id=uuid4().hex,
        commune_code=commune_code,
        status=body.status,
        note=body.note,
        reporter_label=body.reporter_label or (identity.label if identity else None),
        source="web",
        reported_at=datetime.now(timezone.utc),
    )
    saved = await repo.add_field_report(report)
    log_event(
        log,
        "FIELD_REPORT_ADDED",
        trace_id=trace_id,
        commune=commune_code,
        status=body.status.value,
    )
    return saved


@router.get("/{commune_code}/reports")
async def list_field_reports(
    commune_code: str, request: Request, limit: int = 20
) -> FieldReportList:
    repo = request.app.state.repo
    reports = await repo.list_field_reports(commune_code, limit=max(1, min(limit, 100)))
    return FieldReportList(reports=reports)


@router.get("/{commune_code}/satellite")
async def commune_satellite(commune_code: str, request: Request) -> CommuneSatelliteState:
    """Commune boundary geometry + Google Earth Engine satellite/flood overlays."""
    settings = request.app.state.settings
    trace_id = getattr(request.state, "trace_id", None)
    limiter = get_endpoint_limiter(request)
    client_ip = client_ip_for(request)
    limit = getattr(settings, "satellite_rate_limit_per_min", 15)
    if not await limiter.allow("commune_satellite", client_ip, limit=limit, window_seconds=60):
        log_event(
            log,
            "COMMUNE_SATELLITE_RATE_LIMITED",
            trace_id=trace_id,
            commune=commune_code,
            client=client_ip,
        )
        return problem(
            429,
            "Too many satellite requests",
            "Rate limit exceeded for satellite views; please try again shortly.",
            type_suffix="rate-limited",
            trace_id=trace_id,
            headers={"Retry-After": "60"},
        )
    service = request.app.state.earth_engine
    gazetteer = request.app.state.pipeline.gazetteer
    state = await service.get_commune_satellite(gazetteer, commune_code)
    log_event(
        log,
        "COMMUNE_SATELLITE_VIEWED",
        trace_id=trace_id,
        commune=commune_code,
        gee_status=state.gee_status,
        cached=state.cached,
        flooded_pct=state.stats.flooded_area_pct if state.stats else None,
    )
    return state


async def _flag_satellite_mismatch(task_queue, opinion: SatelliteOpinion) -> None:
    """Queue a pending-approval watch run (never a publish), once per radar pass."""
    tier = opinion.official_risk_tier.value if opinion.official_risk_tier else "unknown"
    try:
        task = await task_queue.enqueue_watch_run(
            commune_code=opinion.commune_code,
            trigger=SATELLITE_MISMATCH_TRIGGER,
            previous_tier=None,
            dedup_key=(
                f"satellite_mismatch:{opinion.commune_code}:{opinion.sar_scene_date}:{tier}"
            ),
        )
        log_event(
            log,
            "SATELLITE_MISMATCH_FLAGGED",
            commune=opinion.commune_code,
            deduplicated=task.deduplicated,
        )
    except Exception:  # noqa: BLE001 - flagging must never fail the opinion response
        log.exception("failed to flag satellite mismatch for commune %s", opinion.commune_code)


@router.get("/{commune_code}/satellite/opinion")
async def commune_satellite_opinion(
    commune_code: str,
    request: Request,
    background_tasks: BackgroundTasks,
    scene_date: date | None = None,
    replay_tier: RiskTier | None = None,
) -> SatelliteOpinion:
    """Blind Gemini radar second opinion; advisory only, never changes the risk tier.

    `?scene_date=YYYY-MM-DD` replays the Sentinel-1 window ending that day and
    `?replay_tier=DANGER` reconciles against that tier instead of the stored one.
    Replays never queue a watch run.
    """
    settings = request.app.state.settings
    trace_id = getattr(request.state, "trace_id", None)
    limiter = get_endpoint_limiter(request)
    client_ip = client_ip_for(request)
    limit = getattr(settings, "satellite_rate_limit_per_min", 15)
    if not await limiter.allow(
        "commune_satellite_opinion", client_ip, limit=limit, window_seconds=60
    ):
        log_event(
            log,
            "COMMUNE_SATELLITE_OPINION_RATE_LIMITED",
            trace_id=trace_id,
            commune=commune_code,
            client=client_ip,
        )
        return problem(
            429,
            "Too many satellite requests",
            "Rate limit exceeded for satellite views; please try again shortly.",
            type_suffix="rate-limited",
            trace_id=trace_id,
            headers={"Retry-After": "60"},
        )
    if scene_date is not None and scene_date > datetime.now(timezone.utc).date():
        return problem(
            422,
            "Invalid scene date",
            "scene_date cannot be in the future.",
            type_suffix="invalid-scene-date",
            trace_id=trace_id,
        )
    opinion = await request.app.state.satellite_inspector.inspect(
        commune_code, scene_date=scene_date, replay_tier=replay_tier
    )
    task_queue = get_task_queue(request)
    replay = scene_date is not None or replay_tier is not None
    if (
        opinion.agreement == "more_water_than_predicted"
        and settings.satellite_mismatch_auto_watch
        and not replay
        and task_queue is not None
    ):
        background_tasks.add_task(_flag_satellite_mismatch, task_queue, opinion)
    log_event(
        log,
        "COMMUNE_SATELLITE_OPINION_VIEWED",
        trace_id=trace_id,
        commune=commune_code,
        agreement=opinion.agreement,
        cached=opinion.cached,
        replay=replay,
    )
    return opinion


@router.get("/{commune_code}")
async def commune_detail(commune_code: str, request: Request) -> CommuneSummary:
    repo = request.app.state.repo
    commune = await repo.get_commune(commune_code)
    if commune is None:
        raise CommuneNotFound(commune_code)
    return CommuneSummary(
        commune_code=commune.code,
        name_kh=commune.name_kh,
        name_en=commune.name_en,
        district_en=commune.district_en,
        province_en=commune.province_en,
        lat=commune.lat,
        lng=commune.lng,
        has_boundary=commune.has_boundary,
    )
