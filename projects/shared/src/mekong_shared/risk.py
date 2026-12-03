"""Spatial inundation risk classification (FR-03, INV-03, IMP-04, IMP-07).

Deterministic, documented rules combining live station state (INV-01) with the
province rain forecast (48h + 7-day + soil saturation), multi-day hydrological
forecasts (GloFAS v4 + Google Flood Hub), per-commune calibrated thresholds,
and the commune's DEM ground elevation. Under conflicting or uncertain signals
the classifier takes the conservative posture (INV-03): escalate the tier,
never downgrade.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

from .confidence import compute_confidence, day_horizon_confidence
from .config import DATA_DIR_DEFAULT
from .models import (
    Commune,
    CommuneCalibration,
    CommuneRisk,
    DailyForecastPoint,
    DailyWeatherPoint,
    FloodForecast,
    FloodReason,
    RiskTier,
    StationSnapshot,
    WeatherSnapshot,
)
from .stations import load_stations

# Thresholds (documented in README; AC-01 requires rate > 0.08 m/hr to reach WARNING+)
RATE_PULSE_M_PER_HR = 0.08
RATE_EMERGING_M_PER_HR = 0.04
# A rapid rise far below alarm (dry-season pulse off a low base) is not yet a
# WARNING: it must be within this many metres of alarm stage to escalate.
PULSE_ESCALATION_ALARM_MARGIN_M = 2.0
RAIN_HEAVY_48H_MM = 60.0
RAIN_ADVISORY_48H_MM = 40.0
RAIN_FLASH_24H_MM = 80.0
RAIN_ADVISORY_7D_MM = 120.0
RAIN_HEAVY_7D_MM = 180.0
RAIN_EXTREME_7D_MM = 250.0
SATURATED_DEEP_SOIL_PCT = 38.0
SATURATED_SURFACE_SOIL_PCT = 42.0
SATURATED_RAIN_MULTIPLIER = 0.85
LEVEE_MARGIN_M = 0.30  # empirical buffer: water surface this close to ground = concern
# Low-lying paddies and floodplain lakes sit below the river surface all dry
# season. Water surface vs DEM ground only signals an emergency once the river
# itself is within this margin of alarm stage; further below, the elevation
# rule caps at ADVISORY (seasonal inundation) and never sets 0h lead time.
ELEVATION_ESCALATION_ALARM_MARGIN_M = 1.5
# The nearest gauge's water surface is only a valid inundation proxy inside the
# flat backwater corridor; 50 km covers the Cambodian Mekong/Bassac floodplain.
# Beyond it a distant gauge says nothing about local ground and must not
# fabricate risk (INV-01). Unknown distance stays conservative (rule applies).
WATER_SURFACE_PROXY_MAX_KM = 50.0
# Beyond 80 km from the nearest river gauge (or in Gulf of Thailand coastal
# provinces), Mekong/Tonle Sap/Bassac river-stage and basin-scale hydrological
# forecasts do not apply; local rainfall rules remain active.
RIVER_INFLUENCE_MAX_KM = 80.0
COASTAL_PROVINCES: frozenset[str] = frozenset({
    "kampot",
    "kep",
    "koh kong",
    "kaoh kong",
    "preah sihanouk",
    "sihanoukville",
})
COASTAL_PROVINCE_CODES: frozenset[str] = frozenset({"07", "09", "18", "23"})

_TIER_SCORE = {RiskTier.NORMAL: 15, RiskTier.ADVISORY: 40, RiskTier.WARNING: 70, RiskTier.DANGER: 95}
_ESCALATE = {
    RiskTier.NORMAL: RiskTier.ADVISORY,
    RiskTier.ADVISORY: RiskTier.WARNING,
    RiskTier.WARNING: RiskTier.DANGER,
    RiskTier.DANGER: RiskTier.DANGER,
}


def _is_saturated_catchment(weather: WeatherSnapshot | None) -> bool:
    if weather is None:
        return False
    if weather.deep_soil_moisture_pct is not None and weather.deep_soil_moisture_pct >= SATURATED_DEEP_SOIL_PCT:
        return True
    return weather.soil_moisture_pct >= SATURATED_SURFACE_SOIL_PCT


def _manning_level(
    station: StationSnapshot,
    q_val: float | None,
    q_ref: float | None,
) -> float | None:
    """Anchor GloFAS discharge ratio to observed gauge stage via damped Manning scaling."""
    if q_val is None or q_ref is None or q_val <= 0.0 or q_ref <= 0.0:
        return None
    stage_span = max(0.5, station.flood_stage_m - station.alarm_stage_m)
    projected = station.level_m + 0.45 * stage_span * math.log(q_val / q_ref)
    return round(projected, 2)


def _peak_rain_lead_day(weather: WeatherSnapshot | None) -> int:
    if weather is None or not weather.daily_forecast:
        return 1
    window = weather.daily_forecast[:7]
    best_idx = max(range(len(window)), key=lambda i: window[i].precipitation_mm)
    return best_idx + 1


def _build_daily_outlook(
    station: StationSnapshot,
    weather: WeatherSnapshot | None,
    flood_forecast: FloodForecast | None,
    base_confidence_score: int,
    *,
    in_watershed: bool = True,
) -> list[DailyForecastPoint]:
    """Build a 7-14 day daily outlook combining hydrological forecast + daily rain."""
    effective_fc = flood_forecast if in_watershed else None
    raw_days = max(
        7,
        effective_fc.forecast_days if effective_fc is not None else 0,
        len(effective_fc.daily_series) if effective_fc is not None else 0,
        len(weather.daily_forecast) if weather is not None else 0,
    )
    horizon_days = min(14, raw_days)

    hydro_by_date: dict[date, DailyForecastPoint] = {}
    hydro_by_idx: list[DailyForecastPoint] = []
    q_ref: float | None = None
    if effective_fc is not None and effective_fc.daily_series:
        hydro_by_idx = list(effective_fc.daily_series)
        for pt in hydro_by_idx:
            hydro_by_date[pt.forecast_date] = pt
            if q_ref is None and pt.discharge_median_m3s is not None and pt.discharge_median_m3s > 0:
                q_ref = pt.discharge_median_m3s
    if q_ref is None and effective_fc is not None and effective_fc.forecast_discharge_m3s:
        if effective_fc.forecast_discharge_m3s > 0:
            q_ref = effective_fc.forecast_discharge_m3s

    weather_by_date: dict[date, DailyWeatherPoint] = {}
    weather_by_idx: list[DailyWeatherPoint] = []
    if weather is not None and weather.daily_forecast:
        weather_by_idx = list(weather.daily_forecast)
        for wpt in weather_by_idx:
            weather_by_date[wpt.forecast_date] = wpt

    # Determine start date from available series or today (UTC)
    if hydro_by_idx:
        start_date = hydro_by_idx[0].forecast_date
    elif weather_by_idx:
        start_date = weather_by_idx[0].forecast_date
    else:
        start_date = datetime.now(timezone.utc).date()

    alarm = station.alarm_stage_m
    flood = station.flood_stage_m
    outlook: list[DailyForecastPoint] = []

    for idx in range(horizon_days):
        lead_day = idx + 1
        fdate = start_date + timedelta(days=idx)
        h_pt = hydro_by_date.get(fdate) or (hydro_by_idx[idx] if idx < len(hydro_by_idx) else None)
        w_pt = weather_by_date.get(fdate) or (weather_by_idx[idx] if idx < len(weather_by_idx) else None)

        med = h_pt.discharge_median_m3s if h_pt is not None else None
        p25 = h_pt.discharge_p25_m3s if h_pt is not None else None
        p75 = h_pt.discharge_p75_m3s if h_pt is not None else None

        proj_level = h_pt.projected_level_m if h_pt is not None else None
        proj_low = h_pt.projected_level_low_m if h_pt is not None else None
        proj_high = h_pt.projected_level_high_m if h_pt is not None else None

        if in_watershed:
            if proj_level is None and med is not None and q_ref is not None:
                proj_level = _manning_level(station, med, q_ref)
            if proj_low is None and p25 is not None and q_ref is not None:
                proj_low = _manning_level(station, p25, q_ref)
            if proj_high is None and p75 is not None and q_ref is not None:
                proj_high = _manning_level(station, p75, q_ref)

        rain_mm = w_pt.precipitation_mm if w_pt is not None else (h_pt.rain_mm if h_pt is not None else None)
        rain_p90 = w_pt.ensemble_p90_mm if w_pt is not None else (h_pt.rain_p90_mm if h_pt is not None else None)

        # Conservative daily tier: max of hydro point tier, projected stage, and daily rain
        day_tier = h_pt.tier if (in_watershed and h_pt is not None) else RiskTier.NORMAL
        ref_level = proj_level if proj_level is not None else station.level_m
        if in_watershed and proj_level is not None:
            if proj_level >= flood:
                day_tier = max(day_tier, RiskTier.DANGER, key=lambda t: t.severity)
            elif proj_level >= alarm:
                day_tier = max(day_tier, RiskTier.WARNING, key=lambda t: t.severity)
            elif proj_level >= alarm - 1.5:
                day_tier = max(day_tier, RiskTier.ADVISORY, key=lambda t: t.severity)

        if rain_mm is not None and rain_mm >= RAIN_FLASH_24H_MM:
            rain_tier = (
                RiskTier.WARNING
                if (in_watershed and ref_level >= alarm - 1.5)
                else RiskTier.ADVISORY
            )
            day_tier = max(day_tier, rain_tier, key=lambda t: t.severity)

        spread_ratio: float | None = None
        if p25 is not None and p75 is not None and med is not None and med > 0:
            spread_ratio = max(0.0, (p75 - p25) / max(med, 1.0))
        elif (
            w_pt is not None
            and w_pt.ensemble_p90_mm is not None
            and w_pt.ensemble_p10_mm is not None
        ):
            denom = max(w_pt.ensemble_p50_mm or w_pt.precipitation_mm or 10.0, 10.0)
            spread_ratio = max(0.0, (w_pt.ensemble_p90_mm - w_pt.ensemble_p10_mm) / denom)

        day_conf = day_horizon_confidence(base_confidence_score, lead_day, spread_ratio)

        outlook.append(
            DailyForecastPoint(
                forecast_date=fdate,
                lead_day=lead_day,
                tier=day_tier,
                projected_level_m=proj_level,
                projected_level_low_m=proj_low,
                projected_level_high_m=proj_high,
                discharge_median_m3s=med,
                discharge_p25_m3s=p25,
                discharge_p75_m3s=p75,
                rain_mm=rain_mm,
                rain_p90_mm=rain_p90,
                confidence_score=day_conf,
            )
        )
    return outlook


class SpatialRiskClassifier:
    def classify(
        self,
        commune: Commune,
        station: StationSnapshot,
        weather: WeatherSnapshot | None,
        *,
        ground_elevation_m: float | None = None,
        levee_margin_m: float | None = None,
        lead_time_multiplier: float = 1.0,
        flood_forecast: FloodForecast | None = None,
        calibration: CommuneCalibration | None = None,
    ) -> CommuneRisk:
        if ground_elevation_m is None:
            ground_elevation_m = commune.ground_elevation_m
        effective_margin = LEVEE_MARGIN_M if levee_margin_m is None else levee_margin_m

        level = station.level_m
        alarm = station.alarm_stage_m
        flood = station.flood_stage_m
        rate = station.rate_of_rise_m_per_hr
        rain48 = weather.precipitation_48h_mm if weather else None
        rain24 = weather.max_rain_24h_mm if weather else None
        rain7d = weather.precipitation_7d_mm if weather else None
        max_rain_24h_7d = (
            weather.max_rain_24h_7d_mm
            if weather is not None and weather.max_rain_24h_7d_mm is not None
            else rain24
        )

        drivers: list[str] = []
        reason = FloodReason.NONE
        tier = RiskTier.NORMAL
        in_watershed = _in_river_watershed(commune)

        # --- river stage rules -------------------------------------------------
        if in_watershed:
            if level >= flood:
                tier, reason = RiskTier.DANGER, FloodReason.RIVER_OVERFLOW
                drivers.append(f"level {level:.2f}m >= flood stage {flood:.2f}m")
            elif level >= alarm and rate >= RATE_PULSE_M_PER_HR:
                tier, reason = RiskTier.DANGER, FloodReason.RIVER_PULSE
                drivers.append(f"above alarm stage with rapid rise {rate:.2f} m/hr")
            elif level >= alarm and rain48 is not None and rain48 >= RAIN_HEAVY_48H_MM:
                tier, reason = RiskTier.DANGER, FloodReason.RIVER_OVERFLOW
                drivers.append(f"above alarm stage and {rain48:.0f}mm rain forecast (48h)")
            elif level >= alarm:
                tier, reason = RiskTier.WARNING, FloodReason.RIVER_OVERFLOW
                drivers.append(f"level {level:.2f}m >= alarm stage {alarm:.2f}m")
            elif rate >= RATE_PULSE_M_PER_HR and level >= alarm - PULSE_ESCALATION_ALARM_MARGIN_M:
                tier, reason = RiskTier.WARNING, FloodReason.RIVER_PULSE
                drivers.append(f"rapid rise {rate:.2f} m/hr (pulse threshold {RATE_PULSE_M_PER_HR})")
            elif rate >= RATE_PULSE_M_PER_HR:
                # Informational only: the emerging-rise rule below lifts it to ADVISORY.
                drivers.append(
                    f"rapid rise {rate:.2f} m/hr ({alarm - level:.2f}m below alarm; capped at advisory)"
                )
            elif rain48 is not None and rain48 >= RAIN_HEAVY_48H_MM and level >= alarm - 1.0:
                tier, reason = RiskTier.WARNING, FloodReason.RIVER_OVERFLOW
                drivers.append(f"{rain48:.0f}mm rain (48h) with level within 1m of alarm stage")

        # --- elevation-based inundation (DEM elevation vs gauge water surface) ---
        zero = _zero_gauge_elevation(station) if in_watershed else None
        if (
            in_watershed
            and ground_elevation_m is not None
            and zero is not None
            and _near_station(commune.distance_to_station_km)
        ):
            water_surface = level + zero
            head = ground_elevation_m - water_surface
            if head <= effective_margin and level < alarm - ELEVATION_ESCALATION_ALARM_MARGIN_M:
                if tier.severity < RiskTier.ADVISORY.severity:
                    tier = RiskTier.ADVISORY
                position = "below" if head <= 0 else f"within {head:.2f}m of"
                drivers.append(
                    f"low-lying ground {ground_elevation_m:.1f}m {position} river surface "
                    f"{water_surface:.2f}m — seasonal inundation possible; "
                    f"river {alarm - level:.2f}m below alarm stage"
                )
            elif head <= 0:
                if tier.severity < RiskTier.DANGER.severity:
                    tier, reason = RiskTier.DANGER, FloodReason.RIVER_OVERFLOW
                drivers.append(
                    f"water surface {water_surface:.2f}m above commune ground {ground_elevation_m:.1f}m"
                )
            elif head <= effective_margin:
                if tier.severity < RiskTier.WARNING.severity:
                    tier, reason = RiskTier.WARNING, FloodReason.RIVER_OVERFLOW
                drivers.append(
                    f"water surface within {head:.2f}m of commune ground {ground_elevation_m:.1f}m"
                )

        # --- rain rules (localized flooding even with a calm river) ------------
        if len(drivers) == 0 or tier.severity < RiskTier.ADVISORY.severity:
            if rain48 is not None and rain48 >= RAIN_ADVISORY_48H_MM:
                tier = RiskTier.ADVISORY
                reason = FloodReason.LOCAL_FLASH_FLOOD if (rain24 or 0) >= RAIN_FLASH_24H_MM else reason
                drivers.append(f"{rain48:.0f}mm rain forecast (48h) >= {RAIN_ADVISORY_48H_MM:.0f}mm")
            elif in_watershed and rate >= RATE_EMERGING_M_PER_HR:
                tier = RiskTier.ADVISORY
                drivers.append(f"emerging rise {rate:.2f} m/hr")
            elif in_watershed and level >= alarm - 2.0:
                tier = RiskTier.ADVISORY
                drivers.append(f"level {level:.2f}m approaching alarm stage {alarm:.2f}m")

        # --- 7-day rainfall + soil saturation rules ----------------------------
        forecast_tier: RiskTier | None = None
        forecast_lead_days: int | None = None
        forecast_lead_hours: int | None = None

        saturated = _is_saturated_catchment(weather)
        sat_mult = SATURATED_RAIN_MULTIPLIER if saturated else 1.0
        adv_7d = RAIN_ADVISORY_7D_MM * sat_mult
        heavy_7d = RAIN_HEAVY_7D_MM * sat_mult
        extreme_7d = RAIN_EXTREME_7D_MM * sat_mult

        river_near_1m = in_watershed and level >= alarm - 1.0
        river_near_1_5m = in_watershed and level >= alarm - 1.5

        if rain7d is not None and rain7d >= adv_7d:
            if rain7d >= extreme_7d:
                rain7d_tier = RiskTier.DANGER if river_near_1m else RiskTier.WARNING
                rain7d_reason = (
                    FloodReason.RIVER_OVERFLOW if river_near_1m else FloodReason.LOCAL_FLASH_FLOOD
                )
            elif rain7d >= heavy_7d:
                rain7d_tier = RiskTier.WARNING if river_near_1_5m else RiskTier.ADVISORY
                rain7d_reason = (
                    FloodReason.RIVER_OVERFLOW if river_near_1_5m else FloodReason.LOCAL_FLASH_FLOOD
                )
            else:
                rain7d_tier = RiskTier.ADVISORY
                rain7d_reason = FloodReason.LOCAL_FLASH_FLOOD

            if rain7d_tier.severity > tier.severity:
                tier = rain7d_tier
                if reason is FloodReason.NONE:
                    reason = rain7d_reason
            forecast_tier = rain7d_tier
            forecast_lead_days = _peak_rain_lead_day(weather)
            drivers.append(f"{rain7d:.0f}mm cumulative rain forecast (7d)")
            if saturated:
                soil_val = (
                    weather.deep_soil_moisture_pct
                    if weather is not None and weather.deep_soil_moisture_pct is not None
                    else (weather.soil_moisture_pct if weather is not None else 0.0)
                )
                drivers.append(f"saturated catchment (soil moisture {soil_val:.0f}%); 7d rain thresholds reduced 15%")

        if max_rain_24h_7d is not None and max_rain_24h_7d >= RAIN_FLASH_24H_MM:
            flash_tier = RiskTier.WARNING if river_near_1_5m else RiskTier.ADVISORY
            if flash_tier.severity > tier.severity:
                tier = flash_tier
            if reason is FloodReason.NONE:
                reason = FloodReason.LOCAL_FLASH_FLOOD
            if forecast_tier is None or flash_tier.severity >= forecast_tier.severity:
                forecast_tier = flash_tier
                forecast_lead_days = _peak_rain_lead_day(weather)
            if not any("24h peak rain" in d for d in drivers):
                drivers.append(
                    f"{max_rain_24h_7d:.0f}mm 24h peak rain within 7d (day {forecast_lead_days or 1})"
                )

        # --- Multi-day hydrological forecast (GloFAS v4 + Google Flood Hub) ----
        effective_flood_forecast = flood_forecast if in_watershed else None
        if effective_flood_forecast is not None:
            if forecast_tier is None or effective_flood_forecast.peak_severity.severity >= forecast_tier.severity:
                forecast_tier = effective_flood_forecast.peak_severity
                if effective_flood_forecast.peak_time is not None:
                    delta_d = (effective_flood_forecast.peak_time - effective_flood_forecast.issued_at).total_seconds() / 86400.0
                    forecast_lead_days = max(1, min(14, int(round(delta_d))))
                else:
                    forecast_lead_days = effective_flood_forecast.forecast_days
            if effective_flood_forecast.peak_severity.severity >= RiskTier.ADVISORY.severity:
                if effective_flood_forecast.peak_severity.severity > tier.severity:
                    tier = effective_flood_forecast.peak_severity
                    if reason is FloodReason.NONE:
                        reason = FloodReason.RIVER_OVERFLOW
                src_list = effective_flood_forecast.sources or [effective_flood_forecast.source]
                if "google_flood_hub" in src_list and "glofas_v4" in src_list:
                    src_label = "GloFAS + Flood Hub"
                elif "google_flood_hub" in src_list or effective_flood_forecast.source == "google_flood_hub":
                    src_label = "Flood Hub"
                else:
                    src_label = "GloFAS v4"
                drivers.append(
                    f"{src_label} {effective_flood_forecast.forecast_days}-day forecast: "
                    f"{effective_flood_forecast.peak_severity.value}"
                )
                if effective_flood_forecast.peak_time is not None:
                    delta_h = (effective_flood_forecast.peak_time - effective_flood_forecast.issued_at).total_seconds() / 3600.0
                    forecast_lead_hours = max(1, min(336, int(round(delta_h))))
                else:
                    forecast_lead_hours = max(24, min(336, effective_flood_forecast.forecast_days * 24))

        # --- telemetry uncertainty: conservative escalation (INV-03) -----------
        if in_watershed and (station.is_stale_fallback or station.source == "cache"):
            if tier.severity >= RiskTier.ADVISORY.severity:
                tier = _ESCALATE[tier]
            drivers.append(f"estimated telemetry ({station.source}); conservative escalation")

        lead_time = (
            self._lead_time_hours(
                level, flood, rate, ground_elevation_m, station, commune.distance_to_station_km
            )
            if in_watershed
            else None
        )
        if lead_time is not None and lead_time > 0 and lead_time_multiplier != 1.0:
            lead_time = max(1, min(168, int(round(lead_time * lead_time_multiplier))))
        if lead_time is None and forecast_lead_hours is not None:
            lead_time = forecast_lead_hours
        if tier is RiskTier.NORMAL and forecast_lead_hours is None:
            lead_time = None

        score = _TIER_SCORE[tier]
        if rain48 is not None and rain48 >= RAIN_HEAVY_48H_MM:
            score = min(100, score + 5)

        raw_horizon = max(
            7,
            effective_flood_forecast.forecast_days if effective_flood_forecast is not None else 0,
            len(effective_flood_forecast.daily_series) if effective_flood_forecast is not None else 0,
            len(weather.daily_forecast) if weather is not None else 0,
        )
        horizon_days = min(14, raw_horizon)

        conf_breakdown, _ = compute_confidence(
            station,
            commune=commune,
            ground_elevation_m=ground_elevation_m,
            weather=weather,
            flood_forecast=effective_flood_forecast,
            calibration=calibration,
            horizon_days=horizon_days,
        )
        daily_outlook = _build_daily_outlook(
            station,
            weather,
            effective_flood_forecast,
            conf_breakdown.score,
            in_watershed=in_watershed,
        )

        return CommuneRisk(
            commune_code=commune.code,
            commune_name_kh=commune.name_kh,
            commune_name_en=commune.name_en,
            province=commune.province_en,
            lat=commune.lat,
            lng=commune.lng,
            tier=tier,
            score=score,
            reason=reason,
            lead_time_hours=lead_time,
            drivers=drivers,
            station_id=station.station_id,
            station_level_m=level,
            estimated=in_watershed and (station.is_stale_fallback or station.source == "cache"),
            forecast_tier=forecast_tier,
            forecast_lead_days=forecast_lead_days,
            confidence_score=conf_breakdown.score,
            confidence_level=conf_breakdown.level,
            forecast_horizon_days=len(daily_outlook),
            forecast_sources=conf_breakdown.sources_used,
            daily_outlook=daily_outlook,
            updated_at=datetime.now(timezone.utc),
        )

    @staticmethod
    def _lead_time_hours(
        level: float,
        flood: float,
        rate: float,
        ground_elevation_m: float | None,
        station: StationSnapshot,
        distance_km: float | None = None,
    ) -> int | None:
        if level >= flood:
            return 0
        if rate <= 0.005:
            return None  # receding or flat: no meaningful arrival estimate
        hours_stage = (flood - level) / rate
        zero = _zero_gauge_elevation(station)
        near_alarm = level >= station.alarm_stage_m - ELEVATION_ESCALATION_ALARM_MARGIN_M
        if ground_elevation_m is not None and zero is not None and near_alarm and _near_station(distance_km):
            head = ground_elevation_m - (level + zero)
            if head <= 0:
                return 0
            hours = min(hours_stage, head / rate)
        else:
            hours = hours_stage
        return max(1, min(168, int(round(hours))))


def _zero_gauge_elevation(station: StationSnapshot) -> float | None:
    """Look up MRC FFW-bulletin gauge zero elevation (m MSL) from stations.json."""
    cfg = load_stations(str(DATA_DIR_DEFAULT)).get(station.station_id)
    return cfg.zero_gauge_elevation_m if cfg is not None else None


def _in_river_watershed(commune: Commune) -> bool:
    """True when the commune lies within the Mekong/Tonle Sap/Bassac gauge corridor.

    Gulf of Thailand coastal provinces (Kampot, Kep, Koh Kong, Preah Sihanouk)
    and communes further than `RIVER_INFLUENCE_MAX_KM` from the nearest gauge
    skip fluvial river-stage and hydrological forecast rules while keeping local
    rainfall rules active. Unknown distance stays conservative (True).
    """
    prov_code = (commune.province_code or "").strip()
    if prov_code in COASTAL_PROVINCE_CODES:
        return False
    prov_name = (commune.province_en or "").strip().lower()
    if prov_name in COASTAL_PROVINCES:
        return False
    if (
        commune.distance_to_station_km is not None
        and commune.distance_to_station_km > RIVER_INFLUENCE_MAX_KM
    ):
        return False
    return True


def _near_station(distance_km: float | None) -> bool:
    """True when the gauge's water surface is a valid proxy for local ground.

    Unknown distance stays conservative (rule applies); beyond the corridor
    radius the elevation rule is suppressed so distant gauges cannot
    fabricate inundation risk (INV-01).
    """
    return distance_km is None or distance_km <= WATER_SURFACE_PROXY_MAX_KM


def classify_commune(
    commune: Commune,
    station: StationSnapshot,
    weather: WeatherSnapshot | None,
    *,
    ground_elevation_m: float | None = None,
    levee_margin_m: float | None = None,
    lead_time_multiplier: float = 1.0,
    flood_forecast: FloodForecast | None = None,
    calibration: CommuneCalibration | None = None,
    classifier: SpatialRiskClassifier | None = None,
) -> CommuneRisk:
    """Convenience wrapper around SpatialRiskClassifier.classify()."""
    engine = classifier or SpatialRiskClassifier()
    return engine.classify(
        commune,
        station,
        weather,
        ground_elevation_m=ground_elevation_m,
        levee_margin_m=levee_margin_m,
        lead_time_multiplier=lead_time_multiplier,
        flood_forecast=flood_forecast,
        calibration=calibration,
    )


def classify_batch(
    communes: list[Commune],
    station: StationSnapshot,
    weather_by_province: dict[str, WeatherSnapshot],
    classifier: SpatialRiskClassifier | None = None,
    *,
    calibrations: dict[str, CommuneCalibration] | None = None,
    flood_forecast: FloodForecast | None = None,
) -> list[CommuneRisk]:
    engine = classifier or SpatialRiskClassifier()
    cal_map = calibrations or {}
    out: list[CommuneRisk] = []
    for c in communes:
        weather = weather_by_province.get(c.province_code or "")
        cal = cal_map.get(c.code)
        out.append(
            engine.classify(
                c,
                station,
                weather,
                levee_margin_m=cal.levee_margin_m if cal is not None else None,
                lead_time_multiplier=cal.lead_time_multiplier if cal is not None else 1.0,
                flood_forecast=flood_forecast,
                calibration=cal,
            )
        )
    return out
