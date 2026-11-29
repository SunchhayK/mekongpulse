"""Unit tests for data-driven multi-factor confidence scoring (confidence.py)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from mekong_shared.confidence import compute_confidence, day_horizon_confidence
from mekong_shared.models import (
    Commune,
    CommuneCalibration,
    FloodForecast,
    RiskTier,
    StationSnapshot,
    WeatherSnapshot,
)


def _commune(*, distance_km: float | None = 5.0, elevation_m: float | None = 9.0) -> Commune:
    return Commune(
        code="030502",
        name_kh="កំពង់ចាម",
        name_en="Kampong Cham",
        province_code="03",
        province_en="Kampong Cham",
        nearest_station_id="019802",
        distance_to_station_km=distance_km,
        ground_elevation_m=elevation_m,
    )


def _station(
    *,
    minutes_ago: int = 15,
    source: str = "live",
    stale: bool = False,
) -> StationSnapshot:
    return StationSnapshot(
        station_id="019802",
        name="Kompong Cham",
        river="Mekong",
        level_m=12.5,
        alarm_stage_m=15.2,
        flood_stage_m=16.2,
        rate_of_rise_m_per_hr=0.01,
        recorded_at=datetime.now(timezone.utc) - timedelta(minutes=minutes_ago),
        source=source,
        is_stale_fallback=stale,
    )


def _weather(
    *,
    rain_7d: float = 80.0,
    spread_mm: float | None = 20.0,
    agreement: float | None = 0.85,
    sources: list[str] | None = None,
) -> WeatherSnapshot:
    return WeatherSnapshot(
        province_code="03",
        latitude=12.0,
        longitude=105.46,
        precipitation_48h_mm=30.0,
        precipitation_7d_mm=rain_7d,
        max_rain_24h_mm=20.0,
        soil_moisture_pct=35.0,
        fetched_at=datetime.now(timezone.utc),
        ensemble_spread_mm=spread_mm,
        ensemble_agreement=agreement,
        ensemble_sources=sources or ["open_meteo_forecast", "google_weathernext3", "ecmwf_ifs025"],
    )


def _forecast(
    *,
    iqr_ratio: float | None = 0.25,
    confidence: float | None = 0.82,
    quality_verified: bool | None = True,
    sources: list[str] | None = None,
) -> FloodForecast:
    return FloodForecast(
        station_id="019802",
        issued_at=datetime.now(timezone.utc),
        forecast_days=14,
        peak_severity=RiskTier.ADVISORY,
        confidence=confidence,
        source="fused",
        quality_verified=quality_verified,
        ensemble_iqr_ratio=iqr_ratio,
        sources=sources or ["glofas_v4", "google_flood_hub"],
    )


def test_full_multi_source_calibrated_scores_high():
    checks = [
        SimpleNamespace(id="rainfall_agreement", status="agree"),
        SimpleNamespace(id="glofas_coherence", status="agree"),
        SimpleNamespace(id="ensemble_agreement", status="agree"),
    ]
    cal = CommuneCalibration(
        commune_code="030502",
        levee_margin_m=0.35,
        lead_time_multiplier=1.0,
        sample_size=12,
        updated_at=datetime.now(timezone.utc),
    )
    breakdown, reasons = compute_confidence(
        _station(),
        commune=_commune(),
        weather=_weather(sources=["open_meteo_forecast", "google_weathernext3", "ecmwf_ifs025"]),
        flood_forecast=_forecast(),
        qc_status="pass",
        age_minutes=15,
        cross_checks=checks,
        calibration=cal,
        verification_precision=0.92,
        horizon_days=10,
    )

    assert breakdown.level == "high"
    assert breakdown.score >= 85
    assert breakdown.calibrated is True
    assert breakdown.horizon_days == 10
    assert len(breakdown.factors) == 6
    assert all(f.label_en and f.label_kh and f.detail_en and f.detail_kh for f in breakdown.factors)
    assert all(f.status != "unavailable" for f in breakdown.factors)
    assert "mrc_telemetry" in breakdown.sources_used
    assert "glofas_v4" in breakdown.sources_used
    assert "google_flood_hub" in breakdown.sources_used
    assert "weathernext_3" in breakdown.sources_used
    assert "ecmwf_ifs" in breakdown.sources_used

    for expected_reason in (
        "fresh_telemetry",
        "qc_clean",
        "near_station",
        "sources_agree",
        "glofas_integrated",
        "flood_hub_verified",
        "ensemble_tight",
        "multi_source_confirmed",
        "calibrated_station",
    ):
        assert expected_reason in reasons


def test_qc_fail_enforces_hard_ceiling_35():
    breakdown, reasons = compute_confidence(
        _station(),
        commune=_commune(),
        weather=_weather(),
        flood_forecast=_forecast(),
        qc_status="fail",
        age_minutes=10,
        cross_checks=[SimpleNamespace(id="rainfall_agreement", status="agree")],
    )
    assert breakdown.score <= 35
    assert breakdown.level == "low"
    assert "qc_fail" in reasons


def test_degraded_telemetry_and_far_station_downgrade():
    stale_breakdown, stale_reasons = compute_confidence(
        _station(minutes_ago=400, source="cache", stale=True),
        commune=_commune(),
        qc_status="pass",
        age_minutes=400,
    )
    assert stale_breakdown.level in ("low", "medium")
    assert stale_breakdown.score < 75
    assert "stale_telemetry" in stale_reasons

    far_breakdown, far_reasons = compute_confidence(
        _station(),
        commune=_commune(distance_km=120.0, elevation_m=None),
        qc_status="pass",
        age_minutes=10,
    )
    assert far_breakdown.score < 75
    assert far_breakdown.level == "medium"
    assert "far_from_station" in far_reasons


def test_wide_ensemble_lowers_hydro_factor_and_emits_reason():
    tight, _ = compute_confidence(
        _station(), commune=_commune(), flood_forecast=_forecast(iqr_ratio=0.15, confidence=0.88), qc_status="pass"
    )
    wide, wide_reasons = compute_confidence(
        _station(), commune=_commune(), flood_forecast=_forecast(iqr_ratio=1.10, confidence=0.35), qc_status="pass"
    )
    assert tight.score > wide.score
    assert "ensemble_wide" in wide_reasons


def test_day_horizon_confidence_decays_monotonically_and_clamps():
    day1 = day_horizon_confidence(88, 1)
    day4 = day_horizon_confidence(88, 4)
    day7 = day_horizon_confidence(88, 7)
    day14 = day_horizon_confidence(88, 14)

    assert day1 == 88
    assert day1 > day4 > day7 > day14 >= 15
    assert day_horizon_confidence(88, 4, day_spread_ratio=0.8) < day4
    assert day_horizon_confidence(100, 1) <= 98
    assert day_horizon_confidence(10, 14, day_spread_ratio=2.0) >= 15
