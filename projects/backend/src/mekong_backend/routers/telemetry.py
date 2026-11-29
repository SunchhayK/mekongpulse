"""Telemetry read APIs + the sync trigger used by Cloud Scheduler."""

from __future__ import annotations

import logging
import math

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from mekong_shared.logging_utils import log_event
from mekong_shared.models import FloodForecast
from mekong_shared.stations import load_stations

from ..deps import require_admin

log = logging.getLogger("mekongpulse.backend")

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])


class StationTelemetry(BaseModel):
    station_id: str
    name: str
    river: str
    level_m: float
    alarm_stage_m: float
    flood_stage_m: float
    rate_of_rise_m_per_hr: float
    recorded_at: str
    is_stale_fallback: bool
    source: str
    staleness_minutes: int | None = None


@router.get("/latest")
async def latest(request: Request) -> list[StationTelemetry]:
    """Latest reading per station, in roster order."""
    settings = request.app.state.settings
    repo = request.app.state.repo
    roster = load_stations(str(settings.data_dir))
    out: list[StationTelemetry] = []
    for station_id in roster:
        snapshot = await repo.latest_observation(station_id)
        if snapshot is None:
            continue
        out.append(
            StationTelemetry(
                station_id=snapshot.station_id,
                name=snapshot.name,
                river=snapshot.river,
                level_m=snapshot.level_m,
                alarm_stage_m=snapshot.alarm_stage_m,
                flood_stage_m=snapshot.flood_stage_m,
                rate_of_rise_m_per_hr=snapshot.rate_of_rise_m_per_hr,
                recorded_at=snapshot.recorded_at.isoformat(),
                is_stale_fallback=snapshot.is_stale_fallback,
                source=snapshot.source,
                staleness_minutes=snapshot.staleness_minutes,
            )
        )
    return out


def _anchor_forecast_series(
    forecast: FloodForecast,
    *,
    base_level_m: float | None,
    stage_span_m: float,
) -> list[dict]:
    """Serialize FloodForecast.daily_series, anchoring levels via damped log discharge ratio."""
    q_ref: float | None = None
    for pt in forecast.daily_series:
        if pt.discharge_median_m3s is not None and pt.discharge_median_m3s > 0:
            q_ref = pt.discharge_median_m3s
            break

    span = max(stage_span_m, 0.5)
    out: list[dict] = []
    for pt in forecast.daily_series:
        level_m = pt.projected_level_m
        level_low_m = pt.projected_level_low_m
        level_high_m = pt.projected_level_high_m

        if (
            level_m is None
            and base_level_m is not None
            and q_ref is not None
            and q_ref > 0
            and pt.discharge_median_m3s is not None
            and pt.discharge_median_m3s > 0
        ):
            level_m = round(
                base_level_m + 0.45 * span * math.log(pt.discharge_median_m3s / q_ref), 3
            )
            if (
                level_low_m is None
                and pt.discharge_p25_m3s is not None
                and pt.discharge_p25_m3s > 0
            ):
                level_low_m = round(
                    base_level_m + 0.45 * span * math.log(pt.discharge_p25_m3s / q_ref), 3
                )
            if (
                level_high_m is None
                and pt.discharge_p75_m3s is not None
                and pt.discharge_p75_m3s > 0
            ):
                level_high_m = round(
                    base_level_m + 0.45 * span * math.log(pt.discharge_p75_m3s / q_ref), 3
                )

        out.append(
            {
                "recorded_at": f"{pt.forecast_date.isoformat()}T00:00:00+00:00",
                "lead_day": pt.lead_day,
                "level_m": level_m,
                "level_low_m": level_low_m,
                "level_high_m": level_high_m,
                "discharge_median_m3s": pt.discharge_median_m3s,
                "discharge_p25_m3s": pt.discharge_p25_m3s,
                "discharge_p75_m3s": pt.discharge_p75_m3s,
                "rain_mm": pt.rain_mm,
                "tier": pt.tier.value,
                "confidence_score": pt.confidence_score,
                "source": forecast.source,
            }
        )
    return out


@router.get("/hydrograph/{station_id}")
async def hydrograph(
    station_id: str,
    request: Request,
    hours: int = Query(default=168, ge=1, le=720),
) -> dict:
    repo = request.app.state.repo
    points = await repo.telemetry_series(station_id, hours=hours)

    forecast_points: list[dict] = []
    forecast_sources: list[str] = []
    try:
        pipeline = getattr(request.app.state, "pipeline", None)
        state_store = getattr(pipeline, "state_store", None) if pipeline is not None else None
        if state_store is not None:
            raw = await state_store.get_json(f"flood_forecast:station:{station_id}")
            if raw is not None:
                ff = (
                    raw
                    if isinstance(raw, FloodForecast)
                    else FloodForecast.model_validate(raw)
                )
                forecast_sources = (
                    list(ff.sources) if ff.sources else ([ff.source] if ff.source else [])
                )
                base_level_m: float | None = points[-1][1] if points else None
                stage_span_m = 1.5
                latest_obs = await repo.latest_observation(station_id)
                if latest_obs is not None:
                    if base_level_m is None:
                        base_level_m = latest_obs.level_m
                    stage_span_m = latest_obs.flood_stage_m - latest_obs.alarm_stage_m
                else:
                    settings = getattr(request.app.state, "settings", None)
                    if settings is not None:
                        cfg = load_stations(str(settings.data_dir)).get(station_id)
                        if cfg is not None:
                            stage_span_m = cfg.flood_stage_m - cfg.alarm_stage_m
                forecast_points = _anchor_forecast_series(
                    ff, base_level_m=base_level_m, stage_span_m=stage_span_m
                )
    except Exception:  # noqa: BLE001 - forecast enrichment must never break hydrograph
        log.warning("hydrograph forecast lookup failed for %s", station_id, exc_info=True)
        forecast_points = []
        forecast_sources = []

    return {
        "station_id": station_id,
        "hours": hours,
        "points": [
            {"t": t.isoformat(), "level_m": level, "rain_mm": rain} for t, level, rain in points
        ],
        "forecast": forecast_points,
        "forecast_sources": forecast_sources,
    }


@router.post("/sync", dependencies=[Depends(require_admin)])
async def run_sync(request: Request, force_fallback: bool = False) -> dict:
    """Poll MRC + weather, re-score every commune, persist results."""
    pipeline = request.app.state.pipeline
    summary, transitions = await pipeline.sync(force_fallback=force_fallback)
    log_event(
        log,
        "TELEMETRY_SYNC_COMPLETE",
        trace_id=getattr(request.state, "trace_id", None),
        stations_polled=summary.stations_polled,
        stations_failed=summary.stations_failed,
        communes_evaluated=summary.communes_evaluated,
        duration_ms=summary.duration_ms,
    )
    return {
        "stations_polled": summary.stations_polled,
        "stations_failed": summary.stations_failed,
        "warnings": [w.model_dump(mode="json") for w in summary.warnings],
        "communes_evaluated": summary.communes_evaluated,
        "communes_skipped": summary.communes_skipped,
        "risk_counts": summary.risk_counts,
        "worst_tier": summary.worst_tier.value if summary.worst_tier else None,
        "transitions": len(transitions),
        "duration_ms": summary.duration_ms,
    }
