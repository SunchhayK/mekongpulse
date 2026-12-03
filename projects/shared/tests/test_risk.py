"""Risk classifier rules: AC-01, AC-02, INV-03 and elevation reasoning."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from mekong_shared.models import Commune, FloodReason, RiskTier, StationSnapshot, WeatherSnapshot
from mekong_shared.risk import SpatialRiskClassifier


def make_commune(code: str = "080404", elevation: float | None = None) -> Commune:
    return Commune(
        code=code,
        name_kh="កោះធំ ក",
        name_en="Kaoh Thum Ka",
        district_code="0804",
        district_kh="កោះធំ",
        district_en="Kaoh Thum",
        province_code="08",
        province_kh="កណ្ដាល",
        province_en="Kandal",
        lat=11.2,
        lng=105.0,
        ground_elevation_m=elevation,
        nearest_station_id="033401",
        distance_to_station_km=5.0,
        has_boundary=True,
    )


def make_station(
    level: float,
    *,
    alarm: float = 10.5,
    flood: float = 12.0,
    rate: float = 0.0,
    station_id: str = "033401",
    stale: bool = False,
    source: str = "live",
) -> StationSnapshot:
    return StationSnapshot(
        station_id=station_id,
        name="Chaktomuk",
        river="Bassac",
        level_m=level,
        alarm_stage_m=alarm,
        flood_stage_m=flood,
        rate_of_rise_m_per_hr=rate,
        recorded_at=datetime.now(timezone.utc),
        is_stale_fallback=stale,
        source=source,
    )


def make_weather(rain48: float = 0.0, rain24: float = 0.0) -> WeatherSnapshot:
    return WeatherSnapshot(
        province_code="08",
        latitude=11.5,
        longitude=105.0,
        precipitation_48h_mm=rain48,
        precipitation_7d_mm=rain48,
        max_rain_24h_mm=rain24,
        soil_moisture_pct=40.0,
        fetched_at=datetime.now(timezone.utc),
    )


@pytest.fixture
def classifier() -> SpatialRiskClassifier:
    return SpatialRiskClassifier()


def test_ac02_far_below_alarm_is_normal(classifier):
    """>2.0 m below alarm stage and no weather threat => NORMAL (AC-02)."""
    risk = classifier.classify(make_commune(), make_station(8.0), make_weather())
    assert risk.tier is RiskTier.NORMAL
    assert risk.reason is FloodReason.NONE


def test_approaching_alarm_is_advisory(classifier):
    risk = classifier.classify(make_commune(), make_station(9.0), make_weather())
    assert risk.tier is RiskTier.ADVISORY


def test_ac01_rapid_pulse_reaches_warning(classifier):
    """rate > 0.08 m/hr must reach WARNING or DANGER (AC-01)."""
    risk = classifier.classify(make_commune(), make_station(9.0, rate=0.09), make_weather())
    assert risk.tier is RiskTier.WARNING
    assert risk.reason is FloodReason.RIVER_PULSE


def test_above_alarm_is_warning(classifier):
    risk = classifier.classify(make_commune(), make_station(10.6), make_weather())
    assert risk.tier is RiskTier.WARNING


def test_dry_season_rapid_rise_far_below_alarm_caps_at_advisory(classifier):
    """Neak Luong dry-season pulse: 4.5 m below alarm stays officer-only ADVISORY."""
    risk = classifier.classify(
        make_commune(),
        make_station(2.99, alarm=7.5, flood=8.0, rate=0.15, station_id="019806"),
        make_weather(),
    )
    assert risk.tier is RiskTier.ADVISORY
    assert risk.reason is not FloodReason.RIVER_PULSE
    assert any("capped at advisory" in d for d in risk.drivers)
    assert any("4.51m below alarm" in d for d in risk.drivers)


def test_rapid_rise_within_alarm_margin_reaches_warning(classifier):
    """Koh Khel: 1.4 m below alarm with a 0.10 m/hr pulse still escalates to WARNING."""
    risk = classifier.classify(
        make_commune(),
        make_station(6.5, alarm=7.9, flood=8.4, rate=0.10, station_id="033402"),
        make_weather(),
    )
    assert risk.tier is RiskTier.WARNING
    assert risk.reason is FloodReason.RIVER_PULSE


def test_normal_tier_carries_no_lead_time(classifier):
    risk = classifier.classify(make_commune(), make_station(8.0, rate=0.01), make_weather())
    assert risk.tier is RiskTier.NORMAL
    assert risk.lead_time_hours is None


def test_above_alarm_with_pulse_is_danger(classifier):
    risk = classifier.classify(make_commune(), make_station(10.6, rate=0.10), make_weather())
    assert risk.tier is RiskTier.DANGER


def test_above_flood_is_danger(classifier):
    risk = classifier.classify(make_commune(), make_station(12.1), make_weather())
    assert risk.tier is RiskTier.DANGER
    assert risk.reason is FloodReason.RIVER_OVERFLOW


def test_heavy_rain_calm_river_is_advisory(classifier):
    """River calm + moderate rain => ADVISORY rain rules."""
    risk = classifier.classify(make_commune(), make_station(8.0), make_weather(rain48=45, rain24=30))
    assert risk.tier is RiskTier.ADVISORY
    assert any("rain" in d for d in risk.drivers)


def test_flash_flood_reason_for_extreme_24h_rain(classifier):
    risk = classifier.classify(make_commune(), make_station(8.0), make_weather(rain48=95, rain24=85))
    assert risk.tier is RiskTier.ADVISORY
    assert risk.reason is FloodReason.LOCAL_FLASH_FLOOD


def test_heavy_rain_near_alarm_is_warning(classifier):
    risk = classifier.classify(
        make_commune(), make_station(9.8), make_weather(rain48=65, rain24=25)
    )
    assert risk.tier is RiskTier.WARNING


def test_heavy_rain_above_alarm_is_danger(classifier):
    risk = classifier.classify(
        make_commune(), make_station(10.6), make_weather(rain48=65, rain24=25)
    )
    assert risk.tier is RiskTier.DANGER


def test_inv03_estimated_telemetry_escalates_conservatively(classifier):
    """INV-03: fallback/cached telemetry never downgrades; it escalates."""
    risk = classifier.classify(
        make_commune(), make_station(9.0, stale=True, source="fallback"), make_weather()
    )
    assert risk.tier is RiskTier.WARNING  # ADVISORY escalated
    assert risk.estimated is True
    assert any("estimated" in d for d in risk.drivers)


def test_elevation_water_surface_near_ground_is_warning(classifier):
    """Gauge datum + DEM near alarm stage: water surface within 0.3m of ground => WARNING."""
    # 033401 zero gauge = -1.02 MSL; level 9.5 (1.0m below alarm) => surface 8.48; ground 8.6
    risk = classifier.classify(make_commune(elevation=8.6), make_station(9.5), make_weather())
    assert risk.tier is RiskTier.WARNING
    assert any("ground" in d for d in risk.drivers)


def test_elevation_water_above_ground_is_danger(classifier):
    """Near alarm stage (within 1.5m), water surface above ground => DANGER."""
    risk = classifier.classify(make_commune(elevation=8.2), make_station(9.5), make_weather())
    assert risk.tier is RiskTier.DANGER


def test_elevation_rule_capped_at_advisory_far_below_alarm(classifier):
    """Dry season: river 2.5m below alarm, low-lying ground below the river surface
    is seasonal inundation, not an emergency => ADVISORY, never WARNING/DANGER."""
    # level 8.0 => surface 6.98 above ground 6.7 (head <= 0)
    risk = classifier.classify(make_commune(elevation=6.7), make_station(8.0), make_weather())
    assert risk.tier is RiskTier.ADVISORY
    assert risk.reason is FloodReason.NONE
    assert any("seasonal inundation possible" in d for d in risk.drivers)
    assert any("river 2.50m below alarm stage" in d for d in risk.drivers)

    # within levee margin: surface 6.98, ground 7.1 => head 0.12 => still capped
    near = classifier.classify(make_commune(elevation=7.1), make_station(8.0), make_weather())
    assert near.tier is RiskTier.ADVISORY


def test_elevation_gate_boundary_is_alarm_minus_1_5m(classifier):
    """Exactly 1.5m below alarm stage the elevation rule may escalate again."""
    # level 9.0 => surface 7.98; ground 7.5 => head <= 0
    risk = classifier.classify(make_commune(elevation=7.5), make_station(9.0), make_weather())
    assert risk.tier is RiskTier.DANGER


def test_elevation_rule_keeps_working_with_unknown_distance(classifier):
    """Missing distance data stays conservative (JRN-02): rule still applies."""
    commune = make_commune(elevation=8.2).model_copy(update={"distance_to_station_km": None})
    risk = classifier.classify(commune, make_station(9.5), make_weather())
    assert risk.tier is RiskTier.DANGER


def test_lead_time_from_stage_rise(classifier):
    risk = classifier.classify(make_commune(), make_station(10.0, rate=0.02), make_weather())
    assert risk.lead_time_hours == 100  # (12.0 - 10.0) / 0.02


def test_lead_time_none_when_flat(classifier):
    risk = classifier.classify(make_commune(), make_station(10.0), make_weather())
    assert risk.lead_time_hours is None


def test_lead_time_zero_when_above_flood(classifier):
    risk = classifier.classify(make_commune(), make_station(12.2), make_weather())
    assert risk.lead_time_hours == 0


def test_lead_time_uses_ground_head_when_lower(classifier):
    # ground 9.5, surface 8.98 => head 0.52 => 26h, earlier than stage-based 100h
    risk = classifier.classify(make_commune(elevation=9.5), make_station(10.0, rate=0.02), make_weather())
    assert risk.lead_time_hours == 26


def test_elevation_rule_suppressed_far_from_station(classifier):
    """INV-01: a gauge >50 km away must not fabricate local inundation risk."""
    commune = make_commune(elevation=6.7).model_copy(update={"distance_to_station_km": 180.0})
    risk = classifier.classify(commune, make_station(8.0), make_weather())
    assert risk.tier is RiskTier.NORMAL
    assert not any("water surface" in d for d in risk.drivers)


def test_lead_time_ignores_ground_head_far_from_station(classifier):
    """Between 50 km (DEM proxy cutoff) and 80 km (corridor cutoff): stage lead time applies, not ground head."""
    commune = make_commune(elevation=9.5).model_copy(update={"distance_to_station_km": 65.0})
    risk = classifier.classify(commune, make_station(10.0, rate=0.02), make_weather())
    assert risk.lead_time_hours == 100  # stage-based estimate, not head-based


def test_score_reflects_tier(classifier):
    scores = {}
    for tier_level in (8.0, 9.0, 10.6, 12.1):
        scores[tier_level] = classifier.classify(make_commune(), make_station(tier_level), make_weather()).score
    assert scores[8.0] < scores[9.0] < scores[10.6] < scores[12.1]
    assert all(0 <= s <= 100 for s in scores.values())


def test_flood_hub_multiday_forecast_elevates_tier_and_lead_time():
    """IMP-04: multi-day Flood Hub forecast elevates risk and sets multi-day lead_time_hours."""
    from datetime import timedelta
    from mekong_shared.models import FloodForecast
    from mekong_shared.risk import classify_commune

    issued = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    forecast = FloodForecast(
        station_id="033401",
        issued_at=issued,
        forecast_days=4,
        peak_severity=RiskTier.WARNING,
        peak_time=issued + timedelta(days=4),
    )
    risk = classify_commune(
        make_commune(), make_station(8.0, rate=0.0), make_weather(), flood_forecast=forecast
    )
    assert risk.tier is RiskTier.WARNING
    assert risk.forecast_tier is RiskTier.WARNING
    assert risk.forecast_lead_days == 4
    assert risk.lead_time_hours == 96
    assert any("Flood Hub" in d for d in risk.drivers)


def test_calibrated_levee_margin_and_lead_time_multiplier(classifier):
    """IMP-07: per-commune levee_margin_m and lead_time_multiplier override defaults."""
    # water surface = 9.5 - 1.02 = 8.48; ground = 8.90 => head = 0.42m
    # default margin 0.30m -> ADVISORY (approaching alarm); calibrated margin 0.50m -> WARNING
    default_risk = classifier.classify(make_commune(elevation=8.9), make_station(9.5), make_weather())
    assert default_risk.tier is RiskTier.ADVISORY

    calibrated = classifier.classify(
        make_commune(elevation=8.9),
        make_station(9.5),
        make_weather(),
        levee_margin_m=0.50,
    )
    assert calibrated.tier is RiskTier.WARNING

    lead_scaled = classifier.classify(
        make_commune(),
        make_station(10.0, rate=0.02),
        make_weather(),
        lead_time_multiplier=0.5,
    )
    assert lead_scaled.lead_time_hours == 50  # 100 * 0.5


def test_7day_rain_and_saturated_soil_lowers_thresholds(classifier):
    # 105mm 7d rain: below 120mm dry threshold -> NORMAL; with saturated deep soil (>=38%),
    # threshold scales by 0.85 to 102mm -> ADVISORY + saturated driver.
    dry = make_weather(rain48=20, rain24=15).model_copy(
        update={"precipitation_7d_mm": 105.0, "soil_moisture_pct": 30.0, "deep_soil_moisture_pct": 30.0}
    )
    assert classifier.classify(make_commune(), make_station(8.0), dry).tier is RiskTier.NORMAL

    wet = dry.model_copy(update={"deep_soil_moisture_pct": 40.0})
    wet_risk = classifier.classify(make_commune(), make_station(8.0), wet)
    assert wet_risk.tier is RiskTier.ADVISORY
    assert any("saturated" in d.lower() for d in wet_risk.drivers)


def test_7day_flash_rain_peak_sets_forecast_lead_days(classifier):
    from datetime import date, timedelta
    from mekong_shared.models import DailyWeatherPoint

    today = date(2026, 10, 16)
    days = [
        DailyWeatherPoint(forecast_date=today + timedelta(days=i), precipitation_mm=95.0 if i == 4 else 5.0)
        for i in range(7)
    ]
    weather = make_weather(rain48=10, rain24=5).model_copy(
        update={
            "precipitation_7d_mm": 125.0,
            "max_rain_24h_7d_mm": 95.0,
            "daily_forecast": days,
            "soil_moisture_pct": 30.0,
        }
    )
    # Level 9.2 >= alarm (10.5) - 1.5 = 9.0 -> WARNING, peak on day 5 (index 4)
    risk = classifier.classify(make_commune(), make_station(9.2), weather)
    assert risk.tier is RiskTier.WARNING
    assert risk.forecast_lead_days == 5


def test_glofas_daily_outlook_manning_anchoring_and_confidence(classifier):
    from datetime import date, timedelta
    from mekong_shared.models import DailyForecastPoint, FloodForecast

    issued = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    start = date(2026, 10, 16)
    series = [
        DailyForecastPoint(
            forecast_date=start + timedelta(days=i),
            lead_day=i + 1,
            tier=RiskTier.WARNING if i == 6 else RiskTier.NORMAL,
            discharge_median_m3s=10000.0 + i * 2000.0,
            discharge_p25_m3s=8500.0 + i * 1600.0,
            discharge_p75_m3s=12000.0 + i * 2400.0,
            confidence_score=80,
        )
        for i in range(10)
    ]
    fc = FloodForecast(
        station_id="033401",
        issued_at=issued,
        forecast_days=10,
        peak_severity=RiskTier.WARNING,
        peak_time=issued + timedelta(days=7),
        forecast_discharge_m3s=28000.0,
        confidence=0.82,
        source="glofas_v4",
        ensemble_iqr_ratio=0.30,
        daily_series=series,
        sources=["glofas_v4"],
    )
    risk = classifier.classify(make_commune(), make_station(8.5), make_weather(), flood_forecast=fc)
    assert risk.forecast_horizon_days == 10
    assert len(risk.daily_outlook) == 10
    assert risk.confidence_score is not None and 0 <= risk.confidence_score <= 100
    assert risk.confidence_level in ("high", "medium", "low")
    assert "glofas_v4" in risk.forecast_sources
    day7 = risk.daily_outlook[6]
    assert day7.projected_level_m is not None and day7.projected_level_m > 8.5
    assert day7.projected_level_low_m is not None and day7.projected_level_high_m is not None
    assert day7.projected_level_low_m < day7.projected_level_m < day7.projected_level_high_m
    assert risk.daily_outlook[0].confidence_score >= risk.daily_outlook[9].confidence_score


# --- FR-01: DEM zero-gauge from stations.json & watershed/corridor gating ---


@pytest.mark.parametrize(
    ("station_id", "level", "alarm", "flood", "danger_ground", "warning_ground"),
    [
        # Levels sit within 1.5m of alarm stage so the elevation rule may escalate.
        # Neak Luong (019806): zero_gauge = -0.33 -> surface = 6.17
        ("019806", 6.5, 7.5, 8.0, 6.0, 6.3),
        # Stung Treng (014501): zero_gauge = 36.79 -> surface = 46.29
        ("014501", 9.5, 10.7, 12.0, 46.0, 46.5),
        # Kratie (014901): zero_gauge = -1.08 -> surface = 19.92
        ("014901", 21.0, 22.0, 23.0, 19.5, 20.1),
    ],
)
def test_dem_inundation_reads_zero_gauge_from_stations_json(
    classifier, station_id, level, alarm, flood, danger_ground, warning_ground
):
    """DEM water-surface check must work for all stations with zero_gauge_elevation_m."""
    st = make_station(level, alarm=alarm, flood=flood, station_id=station_id)
    danger_risk = classifier.classify(make_commune(elevation=danger_ground), st, make_weather())
    assert danger_risk.tier is RiskTier.DANGER
    assert danger_risk.reason is FloodReason.RIVER_OVERFLOW
    assert any("water surface" in d for d in danger_risk.drivers)

    warning_risk = classifier.classify(make_commune(elevation=warning_ground), st, make_weather())
    assert warning_risk.tier is RiskTier.WARNING
    assert warning_risk.reason is FloodReason.RIVER_OVERFLOW
    assert any("water surface" in d for d in warning_risk.drivers)


def test_dry_season_neak_luong_low_ground_is_advisory_not_danger(classifier):
    """Live regression: Neak Luong at 3.03m vs 7.5m alarm flagged Kandal/Takeo DANGER."""
    st = make_station(3.03, alarm=7.5, flood=8.0, station_id="019806")  # surface 2.70
    risk = classifier.classify(make_commune(elevation=2.0), st, make_weather())
    assert risk.tier is RiskTier.ADVISORY
    assert any("river 4.47m below alarm stage" in d for d in risk.drivers)


def test_lead_time_ignores_ground_head_far_below_alarm(classifier):
    """Dry-season ground below river surface must not report 0h (flooding now)."""
    risk = classifier.classify(make_commune(elevation=6.7), make_station(8.0, rate=0.05), make_weather())
    assert risk.lead_time_hours == 80  # (12.0 - 8.0) / 0.05 stage-based


def test_dem_inundation_skipped_when_station_zero_gauge_is_none(classifier):
    """Edge case: Kompong Cham (019802) has zero_gauge_elevation_m=None -> stage-only."""
    st = make_station(12.0, alarm=15.2, flood=16.2, station_id="019802")
    risk = classifier.classify(make_commune(elevation=5.0), st, make_weather())
    assert risk.tier is RiskTier.NORMAL
    assert not any("water surface" in d for d in risk.drivers)


@pytest.mark.parametrize(
    ("province_en", "province_code"),
    [
        ("Kampot", "07"),
        ("Kep", "23"),
        ("Koh Kong", "09"),
        ("Preah Sihanouk", "18"),
        ("Sihanoukville", "18"),
    ],
)
def test_coastal_provinces_ignore_river_and_hydro_forecasts_when_dry(
    classifier, province_en, province_code
):
    """Coastal provinces outside the Mekong/Tonle Sap/Bassac basin stay NORMAL when dry."""
    from datetime import timedelta
    from mekong_shared.models import FloodForecast

    coastal = make_commune(code="070101", elevation=4.0).model_copy(
        update={
            "province_en": province_en,
            "province_code": province_code,
            "distance_to_station_km": 60.0,
        }
    )
    issued = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    fc = FloodForecast(
        station_id="033401",
        issued_at=issued,
        forecast_days=5,
        peak_severity=RiskTier.DANGER,
        peak_time=issued + timedelta(days=3),
        source="glofas_v4+google_flood_hub",
        sources=["glofas_v4", "google_flood_hub"],
    )
    flooding_station = make_station(12.5, rate=0.12)
    risk = classifier.classify(coastal, flooding_station, make_weather(), flood_forecast=fc)
    assert risk.tier is RiskTier.NORMAL
    assert risk.reason is FloodReason.NONE
    assert risk.lead_time_hours is None
    assert risk.forecast_tier is None
    assert not any(
        kw in d.lower() for d in risk.drivers for kw in ("flood stage", "alarm", "glofas", "flood hub", "water surface")
    )


def test_out_of_corridor_commune_beyond_80km_ignores_river_and_hydro_forecasts(classifier):
    """Non-coastal commune >80 km from nearest river gauge ignores distant river alerts when dry."""
    from datetime import timedelta
    from mekong_shared.models import FloodForecast

    far = make_commune(elevation=4.0).model_copy(update={"distance_to_station_km": 85.0})
    issued = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    fc = FloodForecast(
        station_id="033401",
        issued_at=issued,
        forecast_days=4,
        peak_severity=RiskTier.WARNING,
        peak_time=issued + timedelta(days=2),
        source="glofas_v4",
        sources=["glofas_v4"],
    )
    risk = classifier.classify(far, make_station(12.5, rate=0.12), make_weather(), flood_forecast=fc)
    assert risk.tier is RiskTier.NORMAL
    assert risk.reason is FloodReason.NONE
    assert risk.lead_time_hours is None


def test_coastal_and_far_communes_escalate_to_local_flash_flood_on_heavy_rain(classifier):
    """Coastal and >80 km communes still escalate to LOCAL_FLASH_FLOOD on >=80mm 24h rain."""
    coastal = make_commune(code="070101").model_copy(
        update={"province_en": "Kampot", "province_code": "07", "distance_to_station_km": 60.0}
    )
    far = make_commune().model_copy(update={"distance_to_station_km": 95.0})
    heavy_rain = make_weather(rain48=95.0, rain24=85.0)
    flooding_station = make_station(12.5, rate=0.12)

    for commune in (coastal, far):
        risk = classifier.classify(commune, flooding_station, heavy_rain)
        assert risk.tier.severity >= RiskTier.ADVISORY.severity
        assert risk.reason is FloodReason.LOCAL_FLASH_FLOOD
        assert not any("flood stage" in d for d in risk.drivers)


def test_unknown_distance_remains_conservative_for_basin_commune(classifier):
    """Edge case: distance_to_station_km=None on a basin commune still applies river rules."""
    commune = make_commune().model_copy(update={"distance_to_station_km": None})
    risk = classifier.classify(commune, make_station(12.2), make_weather())
    assert risk.tier is RiskTier.DANGER
    assert risk.reason is FloodReason.RIVER_OVERFLOW
