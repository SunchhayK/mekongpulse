"""Data-driven 0-100 confidence scoring with 6 weighted factors and horizon decay.

Replaces the heuristic 3-level confidence downgrade ladder with a continuous,
renormalized multi-source confidence model while preserving backward-compatible
reason IDs and hard safety ceilings for failed QC or degraded telemetry.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, Literal

from .models import (
    Commune,
    CommuneCalibration,
    ConfidenceBreakdown,
    ConfidenceFactor,
    FloodForecast,
    StationSnapshot,
    WeatherSnapshot,
)

# Mirrors risk.WATER_SURFACE_PROXY_MAX_KM without creating a circular import.
_WATER_SURFACE_PROXY_MAX_KM = 50.0

_FACTOR_WEIGHTS: dict[str, float] = {
    "telemetry_quality": 0.22,
    "spatial_proximity": 0.16,
    "hydro_ensemble": 0.20,
    "weather_ensemble": 0.18,
    "cross_source_agreement": 0.14,
    "empirical_calibration": 0.10,
}

_SOURCE_NORMALIZE: dict[str, str] = {
    "open_meteo_forecast": "open_meteo_forecast",
    "google_weathernext3": "weathernext_3",
    "weathernext_3": "weathernext_3",
    "google_weathernext2": "weathernext_2",
    "weathernext_2": "weathernext_2",
    "ecmwf_ifs025": "ecmwf_ifs",
    "ecmwf_ifs": "ecmwf_ifs",
    "gfs_seamless": "gfs",
    "gfs": "gfs",
    "glofas_v4": "glofas_v4",
    "google_flood_hub": "google_flood_hub",
}

FactorStatus = Literal["strong", "moderate", "weak", "unavailable"]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _factor_status(score: float) -> FactorStatus:
    if score >= 0.75:
        return "strong"
    if score >= 0.45:
        return "moderate"
    return "weak"


def _age_curve(age_minutes: int) -> float:
    """Smooth piecewise-linear freshness curve.

    <=30m: 1.0, <=90m: 1.0->0.90, <=360m: 0.90->0.65, >360m: 0.30.
    """
    if age_minutes <= 30:
        return 1.0
    if age_minutes <= 90:
        return 1.0 - 0.10 * ((age_minutes - 30) / 60.0)
    if age_minutes <= 360:
        return 0.90 - 0.25 * ((age_minutes - 90) / 270.0)
    return 0.30


def day_horizon_confidence(
    base_score: int,
    lead_day: int,
    day_spread_ratio: float | None = None,
) -> int:
    """Project base confidence across lead days with exponential decay and spread modulation."""
    day_offset = max(0, lead_day - 1)
    if day_spread_ratio is None:
        spread_mod = 1.0
    else:
        spread_mod = _clamp(1.0 / (1.0 + 0.45 * max(0.0, day_spread_ratio)), 0.70, 1.0)
    decayed = base_score * math.exp(-0.065 * day_offset) * spread_mod
    return int(_clamp(round(decayed), 15, 98))


def _collect_sources(
    weather: WeatherSnapshot | None,
    flood_forecast: FloodForecast | None,
) -> list[str]:
    sources: list[str] = ["mrc_telemetry"]
    if weather is not None:
        raw_weather_sources = weather.ensemble_sources or ["open_meteo_forecast"]
        if "open_meteo_forecast" not in raw_weather_sources:
            sources.append("open_meteo_forecast")
        for raw in raw_weather_sources:
            norm = _SOURCE_NORMALIZE.get(raw, raw)
            if norm and norm not in sources:
                sources.append(norm)
    if flood_forecast is not None:
        raw_flood_sources = flood_forecast.sources or (
            [flood_forecast.source] if flood_forecast.source != "fused" else []
        )
        for raw in raw_flood_sources:
            if raw == "fused":
                continue
            norm = _SOURCE_NORMALIZE.get(raw, raw)
            if norm and norm not in sources:
                sources.append(norm)
    return sources


def compute_confidence(
    station: StationSnapshot,
    *,
    age_minutes: int | None = None,
    freshness: str | None = None,
    qc_status: str = "unavailable",
    commune: Commune | None = None,
    distance_km: float | None = None,
    ground_elevation_m: float | None = None,
    weather: WeatherSnapshot | None = None,
    flood_forecast: FloodForecast | None = None,
    cross_checks: Sequence[Any] | None = None,
    calibration: CommuneCalibration | None = None,
    verification_precision: float | None = None,
    horizon_days: int = 7,
) -> tuple[ConfidenceBreakdown, list[str]]:
    """Compute a 0-100 data-driven confidence score, factor breakdown, and reason IDs."""
    # Resolve effective telemetry age
    if age_minutes is None:
        if freshness == "stale":
            eff_age = 480
        elif freshness == "recent":
            eff_age = 180
        elif freshness == "fresh":
            eff_age = 15
        else:
            now = datetime.now(timezone.utc)
            rec = station.recorded_at
            if rec.tzinfo is None:
                rec = rec.replace(tzinfo=timezone.utc)
            eff_age = max(0, int((now - rec).total_seconds() // 60))
    else:
        eff_age = max(0, int(age_minutes))

    eff_freshness = freshness
    if eff_freshness is None:
        eff_freshness = "fresh" if eff_age <= 90 else ("recent" if eff_age <= 360 else "stale")

    # 1. Telemetry quality (0.22)
    age_factor = _age_curve(eff_age)
    if station.source == "cache":
        source_factor = 0.45
    elif station.source == "fallback" or station.is_stale_fallback:
        source_factor = 0.65
    else:
        source_factor = 1.0

    qc_factors = {"pass": 1.0, "warn": 0.65, "unavailable": 0.78, "fail": 0.10}
    qc_factor = qc_factors.get(qc_status, 0.78)
    telemetry_score = round(_clamp(age_factor * source_factor * qc_factor, 0.0, 1.0), 4)
    telemetry_factor = ConfidenceFactor(
        id="telemetry_quality",
        label_en="Gauge telemetry quality",
        label_kh="គុណភាពទិន្នន័យស្ថានីយ៍វាស់ទឹក",
        weight=_FACTOR_WEIGHTS["telemetry_quality"],
        score=telemetry_score,
        status=_factor_status(telemetry_score),
        detail_en=f"Age {eff_age} min, source {station.source}, QC {qc_status}.",
        detail_kh=f"អាយុទិន្នន័យ {eff_age} នាទី ប្រភព {station.source} និង QC {qc_status}។",
    )

    # 2. Spatial proximity (0.16)
    eff_dist = distance_km if distance_km is not None else (
        commune.distance_to_station_km if commune is not None else None
    )
    eff_elev = ground_elevation_m if ground_elevation_m is not None else (
        commune.ground_elevation_m if commune is not None else None
    )
    if eff_dist is not None:
        prox_score = _clamp(math.exp(-eff_dist / 65.0), 0.20, 1.0)
        dist_en = f"{eff_dist:.1f} km from nearest gauge"
        dist_kh = f"ចម្ងាយ {eff_dist:.1f} គ.ម ពីស្ថានីយ៍ជិតបំផុត"
    else:
        prox_score = 0.75
        dist_en = "Distance to nearest gauge unknown"
        dist_kh = "មិនស្គាល់ចម្ងាយពីស្ថានីយ៍ជិតបំផុត"
    if eff_elev is not None:
        prox_score = min(1.0, prox_score + 0.05)
        dist_en += f" (DEM {eff_elev:.1f} m)"
        dist_kh += f" (កម្ពស់ដី {eff_elev:.1f} ម៉ែត្រ)"
    prox_score = round(prox_score, 4)
    proximity_factor = ConfidenceFactor(
        id="spatial_proximity",
        label_en="Spatial proximity & elevation",
        label_kh="ចម្ងាយភូមិសាស្ត្រ និងកម្ពស់ដី",
        weight=_FACTOR_WEIGHTS["spatial_proximity"],
        score=prox_score,
        status=_factor_status(prox_score),
        detail_en=dist_en + ".",
        detail_kh=dist_kh + "។",
    )

    # 3. Hydrological ensemble (0.20)
    hydro_score: float | None = None
    if flood_forecast is None:
        hydro_factor = ConfidenceFactor(
            id="hydro_ensemble",
            label_en="Hydrological forecast ensemble",
            label_kh="ព្យាករណ៍ជលសាស្ត្រពហុម៉ូដែល",
            weight=_FACTOR_WEIGHTS["hydro_ensemble"],
            score=0.0,
            status="unavailable",
            detail_en="No multi-day hydrological forecast available.",
            detail_kh="មិនមានព្យាករណ៍ជលសាស្ត្រច្រើនថ្ងៃទេ។",
        )
    else:
        iqr_score = (
            _clamp(1.0 / (1.0 + 1.5 * max(0.0, flood_forecast.ensemble_iqr_ratio)), 0.15, 0.95)
            if flood_forecast.ensemble_iqr_ratio is not None
            else None
        )
        fh_conf = flood_forecast.confidence
        if iqr_score is not None and fh_conf is not None:
            hydro_score = 0.6 * iqr_score + 0.4 * fh_conf
        elif iqr_score is not None:
            hydro_score = iqr_score
        elif fh_conf is not None:
            hydro_score = fh_conf
        else:
            hydro_score = 0.65
        if flood_forecast.quality_verified is True:
            hydro_score = min(1.0, hydro_score + 0.06)
        hydro_score = round(_clamp(hydro_score, 0.15, 1.0), 4)
        iqr_part_en = (
            f"IQR ratio {flood_forecast.ensemble_iqr_ratio:.2f}"
            if flood_forecast.ensemble_iqr_ratio is not None
            else f"source confidence {int(round(hydro_score * 100))}%"
        )
        iqr_part_kh = (
            f"សមាមាត្រគម្លាត IQR {flood_forecast.ensemble_iqr_ratio:.2f}"
            if flood_forecast.ensemble_iqr_ratio is not None
            else f"ភាពជឿជាក់ប្រភព {int(round(hydro_score * 100))}%"
        )
        verified_en = ", Flood Hub verified" if flood_forecast.quality_verified else ""
        verified_kh = " និងផ្ទៀងផ្ទាត់ដោយ Flood Hub" if flood_forecast.quality_verified else ""
        hydro_factor = ConfidenceFactor(
            id="hydro_ensemble",
            label_en="Hydrological forecast ensemble",
            label_kh="ព្យាករណ៍ជលសាស្ត្រពហុម៉ូដែល",
            weight=_FACTOR_WEIGHTS["hydro_ensemble"],
            score=hydro_score,
            status=_factor_status(hydro_score),
            detail_en=f"{flood_forecast.forecast_days}-day hydro forecast ({iqr_part_en}{verified_en}).",
            detail_kh=f"ព្យាករណ៍ជលសាស្ត្រ {flood_forecast.forecast_days} ថ្ងៃ ({iqr_part_kh}{verified_kh})។",
        )

    # 4. Weather ensemble (0.18)
    weather_score: float | None = None
    has_weather_ens = weather is not None and (
        weather.ensemble_agreement is not None or weather.ensemble_spread_mm is not None
    )
    if not has_weather_ens or weather is None:
        weather_factor = ConfidenceFactor(
            id="weather_ensemble",
            label_en="Weather ensemble agreement",
            label_kh="ភាពស្របគ្នានៃព្យាករណ៍អាកាសធាតុ",
            weight=_FACTOR_WEIGHTS["weather_ensemble"],
            score=0.0,
            status="unavailable",
            detail_en="No probabilistic weather ensemble loaded.",
            detail_kh="មិនមានទិន្នន័យព្យាករណ៍អាកាសធាតុពហុម៉ូដែលទេ។",
        )
    else:
        spread_score: float | None = None
        if weather.ensemble_spread_mm is not None:
            rel_spread = max(0.0, weather.ensemble_spread_mm) / max(weather.precipitation_7d_mm, 15.0)
            spread_score = _clamp(1.0 / (1.0 + 0.8 * rel_spread), 0.15, 0.95)
        agree_score = (
            _clamp(weather.ensemble_agreement, 0.0, 1.0)
            if weather.ensemble_agreement is not None
            else None
        )
        if agree_score is not None and spread_score is not None:
            weather_score = 0.55 * agree_score + 0.45 * spread_score
        elif agree_score is not None:
            weather_score = agree_score
        else:
            weather_score = spread_score if spread_score is not None else 0.65
        weather_score = round(_clamp(weather_score, 0.15, 1.0), 4)
        spread_en = (
            f"7d spread {weather.ensemble_spread_mm:.0f} mm"
            if weather.ensemble_spread_mm is not None
            else "multi-model spread checked"
        )
        agree_en = (
            f", model agreement {int(round(agree_score * 100))}%"
            if agree_score is not None
            else ""
        )
        spread_kh = (
            f"គម្លាតភ្លៀង 7 ថ្ងៃ {weather.ensemble_spread_mm:.0f} ម.ម"
            if weather.ensemble_spread_mm is not None
            else "បានពិនិត្យគម្លាតម៉ូដែល"
        )
        agree_kh = (
            f" ភាពស្របគ្នា {int(round(agree_score * 100))}%"
            if agree_score is not None
            else ""
        )
        weather_factor = ConfidenceFactor(
            id="weather_ensemble",
            label_en="Weather ensemble agreement",
            label_kh="ភាពស្របគ្នានៃព្យាករណ៍អាកាសធាតុ",
            weight=_FACTOR_WEIGHTS["weather_ensemble"],
            score=weather_score,
            status=_factor_status(weather_score),
            detail_en=f"Ensemble rainfall ({spread_en}{agree_en}).",
            detail_kh=f"ព្យាករណ៍ភ្លៀងពហុម៉ូដែល ({spread_kh}{agree_kh})។",
        )

    # 5. Cross-source agreement (0.14)
    checks = list(cross_checks or [])
    active_checks = [c for c in checks if getattr(c, "status", None) in ("agree", "disagree")]
    agree_count = sum(1 for c in active_checks if getattr(c, "status", None) == "agree")
    disagree_count = len(active_checks) - agree_count
    if not active_checks:
        cross_factor = ConfidenceFactor(
            id="cross_source_agreement",
            label_en="Cross-source verification",
            label_kh="ការផ្ទៀងផ្ទាត់ឆ្លងប្រភព",
            weight=_FACTOR_WEIGHTS["cross_source_agreement"],
            score=0.0,
            status="unavailable",
            detail_en="No independent cross-checks available.",
            detail_kh="មិនមានការផ្ទៀងផ្ទាត់ឆ្លងប្រភពឯករាជ្យទេ។",
        )
    else:
        cross_score = round(agree_count / len(active_checks), 4)
        cross_factor = ConfidenceFactor(
            id="cross_source_agreement",
            label_en="Cross-source verification",
            label_kh="ការផ្ទៀងផ្ទាត់ឆ្លងប្រភព",
            weight=_FACTOR_WEIGHTS["cross_source_agreement"],
            score=cross_score,
            status=_factor_status(cross_score),
            detail_en=f"{agree_count} of {len(active_checks)} active cross-checks agree.",
            detail_kh=f"ការផ្ទៀងផ្ទាត់ {agree_count} ក្នុងចំណោម {len(active_checks)} ស្របគ្នា។",
        )

    # 6. Empirical calibration (0.10)
    has_cal = (calibration is not None and calibration.sample_size > 0) or (
        verification_precision is not None
    )
    if not has_cal:
        cal_factor = ConfidenceFactor(
            id="empirical_calibration",
            label_en="Field calibration history",
            label_kh="ការក្រិតតាមទិន្នន័យជាក់ស្តែង",
            weight=_FACTOR_WEIGHTS["empirical_calibration"],
            score=0.0,
            status="unavailable",
            detail_en="No field verification reports calibrated for this commune yet.",
            detail_kh="មិនទាន់មានរបាយការណ៍ផ្ទៀងផ្ទាត់ជាក់ស្តែងសម្រាប់ឃុំនេះទេ។",
        )
    else:
        samples = calibration.sample_size if calibration is not None else 0
        maturity = min(1.0, samples / 10.0) if samples > 0 else 0.5
        prec = _clamp(verification_precision, 0.0, 1.0) if verification_precision is not None else 0.75
        cal_score = round(_clamp(0.45 * maturity + 0.55 * prec, 0.0, 1.0), 4)
        cal_factor = ConfidenceFactor(
            id="empirical_calibration",
            label_en="Field calibration history",
            label_kh="ការក្រិតតាមទិន្នន័យជាក់ស្តែង",
            weight=_FACTOR_WEIGHTS["empirical_calibration"],
            score=cal_score,
            status=_factor_status(cal_score),
            detail_en=f"Calibrated from {samples} field samples (precision {int(round(prec * 100))}%).",
            detail_kh=f"ក្រិតតាមគំរូជាក់ស្តែង {samples} ករណី (ភាពត្រឹមត្រូវ {int(round(prec * 100))}%)។",
        )

    factors = [
        telemetry_factor,
        proximity_factor,
        hydro_factor,
        weather_factor,
        cross_factor,
        cal_factor,
    ]

    available = [f for f in factors if f.status != "unavailable"]
    available_weight = sum(f.weight for f in available)
    if available_weight > 0:
        weighted_avg = sum(f.weight * f.score for f in available) / available_weight
    else:
        weighted_avg = 0.5

    coverage_scale = 0.78 + 0.22 * min(1.0, available_weight)
    raw_score = int(round(_clamp(weighted_avg * coverage_scale * 100.0, 0.0, 100.0)))

    # Hard ceilings: never overstate confidence on failed QC or degraded telemetry.
    is_degraded_telemetry = (
        station.is_stale_fallback
        or station.source in ("fallback", "cache")
        or eff_freshness == "stale"
    )
    if qc_status == "fail":
        score = min(raw_score, 35)
    elif qc_status == "warn" or is_degraded_telemetry:
        score = min(raw_score, 74)
    else:
        score = raw_score

    if score >= 75:
        level: Literal["high", "medium", "low"] = "high"
    elif score >= 45:
        level = "medium"
    else:
        level = "low"

    sources_used = _collect_sources(weather, flood_forecast)

    # Backward-compatible reason IDs first, then additive IDs.
    reasons: list[str] = []
    if is_degraded_telemetry:
        reasons.append("stale_telemetry")
    else:
        reasons.append("fresh_telemetry")

    if qc_status == "fail":
        reasons.append("qc_fail")
    elif qc_status == "warn":
        reasons.append("qc_warning")
    elif qc_status == "pass":
        reasons.append("qc_clean")

    if eff_dist is not None and eff_dist > _WATER_SURFACE_PROXY_MAX_KM:
        reasons.append("far_from_station")
    elif eff_dist is not None:
        reasons.append("near_station")

    if disagree_count > 0:
        reasons.append("source_disagree")
    elif agree_count > 0:
        reasons.append("sources_agree")

    # Additive reason IDs (emitted only when the corresponding signal is active)
    if flood_forecast is not None and (
        "glofas_v4" in (flood_forecast.sources or []) or flood_forecast.source == "glofas_v4"
    ):
        reasons.append("glofas_integrated")
    if flood_forecast is not None and flood_forecast.quality_verified is True:
        reasons.append("flood_hub_verified")

    ens_scores = [s for s in (hydro_score, weather_score) if s is not None]
    if ens_scores:
        mean_ens = sum(ens_scores) / len(ens_scores)
        if mean_ens >= 0.75:
            reasons.append("ensemble_tight")
        elif mean_ens < 0.45:
            reasons.append("ensemble_wide")

    if len(sources_used) >= 3 and disagree_count == 0 and agree_count >= 2:
        reasons.append("multi_source_confirmed")

    if calibration is not None and calibration.sample_size > 0:
        reasons.append("calibrated_station")

    breakdown = ConfidenceBreakdown(
        score=score,
        level=level,
        calibrated=has_cal,
        sources_used=sources_used,
        horizon_days=max(1, horizon_days),
        factors=factors,
    )
    return breakdown, reasons
