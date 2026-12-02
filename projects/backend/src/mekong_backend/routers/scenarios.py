"""What-if basin scenarios and harvest-window triage.

Both re-use the production rule engine (`SpatialRiskClassifier` +
`AgriDecisionEngine`) over stored inputs; no hydrodynamic modelling.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from mekong_shared.models import CropStage, CropType, RiskTier
from mekong_shared.scenario import (
    MAX_RAIN_DELTAS,
    MAX_STATION_DELTAS,
    RAIN_DELTA_BOUNDS_MM,
    STATION_DELTA_BOUNDS_M,
    build_harvest_triage,
    harvest_triage_to_csv,
    simulate_basin_scenario,
    validate_scenario_deltas,
)
from pydantic import BaseModel, Field, field_validator

from ..deps import client_ip_for, get_endpoint_limiter
from ..problems import problem

router = APIRouter(prefix="/api/v1", tags=["scenarios"])

class ScenarioRequest(BaseModel):
    station_deltas_m: dict[str, float] = Field(
        default_factory=dict,
        description=(
            f"Gauge level deltas (m), at most {MAX_STATION_DELTAS}, each within "
            f"{STATION_DELTA_BOUNDS_M[0]:g}..{STATION_DELTA_BOUNDS_M[1]:g}"
        ),
    )
    province_rain_deltas_mm: dict[str, float] = Field(
        default_factory=dict,
        description=(
            f"Province rain deltas (mm), at most {MAX_RAIN_DELTAS}, each within "
            f"{RAIN_DELTA_BOUNDS_MM[0]:g}..{RAIN_DELTA_BOUNDS_MM[1]:g}"
        ),
    )
    crop_stage: CropStage = CropStage.RIPENING

    @field_validator("station_deltas_m")
    @classmethod
    def _station_bounds(cls, value: dict[str, float]) -> dict[str, float]:
        validate_scenario_deltas(value, None)
        return value

    @field_validator("province_rain_deltas_mm")
    @classmethod
    def _rain_bounds(cls, value: dict[str, float]) -> dict[str, float]:
        validate_scenario_deltas(None, value)
        return value


@router.post("/scenarios/simulate", response_model=None)
async def simulate(request: Request, body: ScenarioRequest):
    settings = request.app.state.settings
    limiter = get_endpoint_limiter(request)
    # Cheap deterministic compute; generous so a shared venue Wi-Fi IP is not throttled.
    limit = max(getattr(settings, "assess_rate_limit_per_min", 30) * 4, 120)
    if not await limiter.allow(
        "scenario_simulate", client_ip_for(request), limit=limit, window_seconds=60
    ):
        return problem(
            429,
            "Too many scenario requests",
            "Rate limit exceeded for scenario simulations; please try again shortly.",
            type_suffix="rate-limited",
            trace_id=getattr(request.state, "trace_id", None),
            headers={"Retry-After": "60"},
        )
    pipeline = request.app.state.pipeline
    communes, stations, weather, forecasts, calibrations = (
        await pipeline.basin_inputs_with_calibrations()
    )
    try:
        result = simulate_basin_scenario(
            communes,
            stations,
            weather,
            flood_forecasts_by_station=forecasts,
            station_deltas_m=body.station_deltas_m,
            province_rain_deltas_mm=body.province_rain_deltas_mm,
            crop_stage=body.crop_stage,
            calibrations_by_commune=calibrations,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return result.model_dump(mode="json")


async def _triage(
    request: Request,
    crop_stage: CropStage,
    crop_type: CropType,
    min_tier: RiskTier,
    limit: int,
):
    pipeline = request.app.state.pipeline
    return build_harvest_triage(
        pipeline.gazetteer.all_communes(),
        await request.app.state.repo.risk_map(),
        crop_stage=crop_stage,
        crop_type=crop_type,
        min_tier=min_tier,
        limit=max(1, min(limit, 2000)),
    )


@router.get("/triage/harvest")
async def harvest_triage(
    request: Request,
    crop_stage: CropStage = CropStage.RIPENING,
    crop_type: CropType = CropType.RICE,
    min_tier: RiskTier = RiskTier.ADVISORY,
    limit: int = 50,
) -> dict:
    items = await _triage(request, crop_stage, crop_type, min_tier, limit)
    return {
        "items": [item.model_dump(mode="json") for item in items],
        "count": len(items),
        "crop_stage": crop_stage.value,
        "min_tier": min_tier.value,
    }


@router.get("/triage/harvest.csv")
async def harvest_triage_csv(
    request: Request,
    crop_stage: CropStage = CropStage.RIPENING,
    crop_type: CropType = CropType.RICE,
    min_tier: RiskTier = RiskTier.ADVISORY,
    limit: int = 50,
) -> Response:
    items = await _triage(request, crop_stage, crop_type, min_tier, limit)
    return Response(
        content=harvest_triage_to_csv(items),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="mekongpulse-harvest-triage.csv"'},
    )
