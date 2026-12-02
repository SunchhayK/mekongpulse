"""Deterministic what-if simulator and harvest-window triage.

Re-runs the production `SpatialRiskClassifier` over every commune with
overridden gauge water levels and/or province rainfall. There is no
hydrodynamic model here: a scenario answers "what would the live rule engine
say if the gauge read X / the forecast added Y mm", nothing more.
"""

from __future__ import annotations

import csv
import io
import math
import time
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime

from pydantic import BaseModel

from .agronomy import AgriDecisionEngine, primary_directive
from .models import (
    Commune,
    CommuneCalibration,
    CommuneRisk,
    CropStage,
    CropType,
    FloodForecast,
    RiskTier,
    StationSnapshot,
    WeatherSnapshot,
)
from .risk import SpatialRiskClassifier

RULE_TAG = "[Rule: SpatialRiskClassifier]"
AGRONOMY_TAG = "[Rule: AgriDecisionEngine]"
TOP_ESCALATIONS_LIMIT = 25
_NO_LEAD_TIME = 9999

# Bounds shared by the HTTP API and the advisor tool (enforced in the simulator).
MAX_STATION_DELTAS = 15
STATION_DELTA_BOUNDS_M = (-5.0, 10.0)
MAX_RAIN_DELTAS = 25
RAIN_DELTA_BOUNDS_MM = (0.0, 500.0)


def _validate_deltas(
    deltas: Mapping[str, float] | None,
    *,
    label: str,
    unit: str,
    max_entries: int,
    bounds: tuple[float, float],
) -> None:
    if not deltas:
        return
    if len(deltas) > max_entries:
        raise ValueError(f"at most {max_entries} {label} deltas allowed, got {len(deltas)}")
    low, high = bounds
    for key, value in deltas.items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label} delta for {key!r} must be a number") from None
        if not math.isfinite(number):
            raise ValueError(f"{label} delta for {key!r} must be finite")
        if not low <= number <= high:
            raise ValueError(
                f"{label} delta for {key!r} must be between {low:g} and {high:g} {unit}"
            )


def validate_scenario_deltas(
    station_deltas_m: Mapping[str, float] | None,
    province_rain_deltas_mm: Mapping[str, float] | None,
) -> None:
    """Raise ValueError on too many entries, non-finite or out-of-range deltas."""
    _validate_deltas(
        station_deltas_m,
        label="station",
        unit="m",
        max_entries=MAX_STATION_DELTAS,
        bounds=STATION_DELTA_BOUNDS_M,
    )
    _validate_deltas(
        province_rain_deltas_mm,
        label="rain",
        unit="mm",
        max_entries=MAX_RAIN_DELTAS,
        bounds=RAIN_DELTA_BOUNDS_MM,
    )


class HarvestTriageItem(BaseModel):
    rank: int
    commune_code: str
    commune_name_en: str
    commune_name_kh: str
    province: str | None
    tier: RiskTier
    score: int
    lead_time_hours: int | None
    crop_stage: CropStage
    action_code: str
    action_title_en: str
    action_title_kh: str
    urgency: str
    provenance: list[str]


class CommuneScenarioDelta(BaseModel):
    commune_code: str
    commune_name_en: str
    commune_name_kh: str
    province: str | None
    baseline_tier: RiskTier
    scenario_tier: RiskTier
    baseline_score: int
    scenario_score: int
    lead_time_hours: int | None
    drivers: list[str]
    provenance: list[str]


class ScenarioMapRow(BaseModel):
    """Map-only projection of a scenario `CommuneRisk` (keeps the payload small)."""

    commune_code: str
    commune_name_kh: str
    commune_name_en: str
    province: str | None = None
    lat: float | None = None
    lng: float | None = None
    tier: RiskTier
    score: int
    lead_time_hours: int | None = None
    station_id: str | None = None
    station_level_m: float | None = None
    estimated: bool = False

    @classmethod
    def from_risk(cls, risk: CommuneRisk) -> ScenarioMapRow:
        return cls.model_validate({name: getattr(risk, name) for name in cls.model_fields})


class ScenarioResult(BaseModel):
    description: str
    applied_station_deltas_m: dict[str, float]
    applied_province_rain_deltas_mm: dict[str, float]
    communes_evaluated: int
    execution_ms: float
    baseline_counts: dict[str, int]
    scenario_counts: dict[str, int]
    escalated_count: int
    top_escalations: list[CommuneScenarioDelta]
    harvest_triage: list[HarvestTriageItem]
    provenance_tags: list[str]
    scenario_risks: list[ScenarioMapRow]


# ---- harvest triage ---------------------------------------------------------


def _triage_key(risk: CommuneRisk) -> tuple[int, int, int]:
    lead = risk.lead_time_hours if risk.lead_time_hours is not None else _NO_LEAD_TIME
    return (-risk.tier.severity, lead, -risk.score)


def build_harvest_triage(
    communes: Sequence[Commune],
    risks: Sequence[CommuneRisk],
    *,
    crop_stage: CropStage = CropStage.RIPENING,
    crop_type: CropType = CropType.RICE,
    min_tier: RiskTier = RiskTier.ADVISORY,
    limit: int = 50,
) -> list[HarvestTriageItem]:
    """Rank communes at or above `min_tier` by severity, lead time, then score.

    Each row carries the primary `AgriDecisionEngine` directive for the given
    crop stage/type. `communes` fills in the province when a risk lacks one.
    """
    province_by_code = {c.code: c.province_en for c in communes}
    engine = AgriDecisionEngine()
    eligible = sorted(
        (r for r in risks if r.tier.at_least(min_tier)),
        key=lambda r: (*_triage_key(r), r.commune_code),
    )
    items: list[HarvestTriageItem] = []
    for rank, risk in enumerate(eligible[:limit], start=1):
        directive = primary_directive(
            engine.evaluate(
                risk.tier,
                crop_stage,
                lead_time_hours=risk.lead_time_hours,
                crop_type=crop_type,
                forecast_tier=risk.forecast_tier,
                forecast_lead_days=risk.forecast_lead_days,
            )
        )
        provenance = [f"[Gauge {risk.station_id}]"] if risk.station_id else []
        provenance += [RULE_TAG, AGRONOMY_TAG]
        items.append(
            HarvestTriageItem(
                rank=rank,
                commune_code=risk.commune_code,
                commune_name_en=risk.commune_name_en,
                commune_name_kh=risk.commune_name_kh,
                province=risk.province or province_by_code.get(risk.commune_code),
                tier=risk.tier,
                score=risk.score,
                lead_time_hours=risk.lead_time_hours,
                crop_stage=crop_stage,
                action_code=directive.action_code,
                action_title_en=directive.title_en,
                action_title_kh=directive.title_kh,
                urgency=directive.urgency.value,
                provenance=provenance,
            )
        )
    return items


_CSV_COLUMNS = list(HarvestTriageItem.model_fields)


def harvest_triage_to_csv(items: Sequence[HarvestTriageItem]) -> str:
    """CSV export for co-ops / PCDM (UTF-8 text; provenance joined with '; ')."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(_CSV_COLUMNS)
    for item in items:
        row = item.model_dump(mode="json")
        row["provenance"] = "; ".join(item.provenance)
        writer.writerow(["" if row[col] is None else row[col] for col in _CSV_COLUMNS])
    return buf.getvalue()


# ---- scenario simulation ----------------------------------------------------


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _resolve_station_deltas(
    snapshots: Mapping[str, StationSnapshot], deltas: Mapping[str, float]
) -> dict[str, float]:
    by_name = {_norm(s.name): sid for sid, s in snapshots.items()}
    resolved: dict[str, float] = {}
    for key, delta in deltas.items():
        sid = key if key in snapshots else by_name.get(_norm(key))
        if sid is None:
            raise ValueError(f"unknown station {key!r}; known: {sorted(by_name)}")
        resolved[sid] = resolved.get(sid, 0.0) + float(delta)
    return resolved


def _resolve_province_deltas(
    communes: Sequence[Commune], deltas: Mapping[str, float]
) -> dict[str, tuple[str, float]]:
    """Map province name (or code) -> {province_code: (province_en, delta_mm)}."""
    by_name: dict[str, tuple[str, str]] = {}
    for c in communes:
        if c.province_code and c.province_en:
            by_name.setdefault(_norm(c.province_en), (c.province_code, c.province_en))
            by_name.setdefault(_norm(c.province_code), (c.province_code, c.province_en))
    resolved: dict[str, tuple[str, float]] = {}
    for key, delta in deltas.items():
        hit = by_name.get(_norm(key))
        if hit is None:
            raise ValueError(f"unknown province {key!r}")
        code, name = hit
        prior = resolved.get(code, (name, 0.0))[1]
        resolved[code] = (name, prior + float(delta))
    return resolved


def _add_rain(value: float | None, delta: float) -> float:
    return max(0.0, (value or 0.0) + delta)


def _apply_rain(
    weather: WeatherSnapshot | None,
    province_code: str,
    delta_mm: float,
    communes: Sequence[Commune],
    now: datetime,
) -> WeatherSnapshot:
    if weather is None:
        pts = [
            (c.lat, c.lng)
            for c in communes
            if c.province_code == province_code
            and c.lat is not None
            and c.lng is not None
        ]
        lat = sum(p[0] for p in pts) / len(pts) if pts else 0.0
        lng = sum(p[1] for p in pts) / len(pts) if pts else 0.0
        weather = WeatherSnapshot(
            province_code=province_code,
            latitude=lat,
            longitude=lng,
            precipitation_48h_mm=0.0,
            precipitation_7d_mm=0.0,
            max_rain_24h_mm=0.0,
            soil_moisture_pct=0.0,
            fetched_at=now,
            ensemble_sources=["scenario"],
        )
    # Mirror the classifier: a missing 7-day 24h peak falls back to the 24h value.
    peak_base = (
        weather.max_rain_24h_7d_mm
        if weather.max_rain_24h_7d_mm is not None
        else weather.max_rain_24h_mm
    )
    return weather.model_copy(
        update={
            "precipitation_48h_mm": _add_rain(weather.precipitation_48h_mm, delta_mm),
            "precipitation_7d_mm": _add_rain(weather.precipitation_7d_mm, delta_mm),
            "max_rain_24h_7d_mm": _add_rain(peak_base, delta_mm),
        }
    )


def _classify_all(
    classifier: SpatialRiskClassifier,
    communes: Sequence[Commune],
    snapshots: Mapping[str, StationSnapshot],
    weather_by_province: Mapping[str, WeatherSnapshot],
    flood_forecasts: Mapping[str, FloodForecast],
    calibrations_by_commune: Mapping[str, CommuneCalibration] | None = None,
) -> list[CommuneRisk]:
    """Same loop as `Pipeline.sync()`: skip ungauged communes, apply calibration."""
    calibrations = calibrations_by_commune or {}
    out: list[CommuneRisk] = []
    for commune in communes:
        station = snapshots.get(commune.nearest_station_id or "")
        if station is None:
            continue
        cal = calibrations.get(commune.code)
        out.append(
            classifier.classify(
                commune,
                station,
                weather_by_province.get(commune.province_code or ""),
                levee_margin_m=cal.levee_margin_m if cal is not None else None,
                lead_time_multiplier=cal.lead_time_multiplier if cal is not None else 1.0,
                flood_forecast=flood_forecasts.get(station.station_id),
                calibration=cal,
            )
        )
    return out


def _counts(risks: Iterable[CommuneRisk]) -> dict[str, int]:
    counts = {t.value: 0 for t in RiskTier}
    for r in risks:
        counts[r.tier.value] += 1
    return counts


def _fmt(value: float) -> str:
    return f"{value:+g}"


def simulate_basin_scenario(
    communes: Sequence[Commune],
    stations: Mapping[str, StationSnapshot] | Iterable[StationSnapshot],
    weather_by_province: Mapping[str, WeatherSnapshot],
    *,
    flood_forecasts_by_station: Mapping[str, FloodForecast] | None = None,
    station_deltas_m: Mapping[str, float] | None = None,
    province_rain_deltas_mm: Mapping[str, float] | None = None,
    crop_stage: CropStage = CropStage.RIPENING,
    now: datetime | None = None,
    calibrations_by_commune: Mapping[str, CommuneCalibration] | None = None,
) -> ScenarioResult:
    """Run baseline and overridden inputs through the live rule engine.

    `stations` is keyed by station_id (or an iterable of snapshots).
    `station_deltas_m` keys are station ids or case-insensitive station names;
    `province_rain_deltas_mm` keys are case-insensitive province names (or
    codes). Unknown keys raise ValueError rather than being silently ignored.
    `now` stamps synthetic weather snapshots for provinces with no forecast.
    `calibrations_by_commune` (commune code -> calibration) must be passed for
    the baseline to match `Pipeline.sync()` tiers exactly.
    """
    validate_scenario_deltas(station_deltas_m, province_rain_deltas_mm)
    started = time.perf_counter()
    now = now or datetime.now(UTC)
    snapshots: dict[str, StationSnapshot] = (
        dict(stations)
        if isinstance(stations, Mapping)
        else {s.station_id: s for s in stations}
    )
    forecasts = flood_forecasts_by_station or {}
    station_deltas = _resolve_station_deltas(snapshots, station_deltas_m or {})
    rain_deltas = _resolve_province_deltas(communes, province_rain_deltas_mm or {})

    scenario_snapshots = dict(snapshots)
    for sid, delta in station_deltas.items():
        snap = snapshots[sid]
        scenario_snapshots[sid] = snap.model_copy(
            update={"level_m": round(snap.level_m + delta, 3)}
        )
    scenario_weather = dict(weather_by_province)
    for code, (_, delta) in rain_deltas.items():
        scenario_weather[code] = _apply_rain(
            weather_by_province.get(code), code, delta, communes, now
        )

    classifier = SpatialRiskClassifier()
    baseline = _classify_all(
        classifier, communes, snapshots, weather_by_province, forecasts,
        calibrations_by_commune,
    )
    scenario = _classify_all(
        classifier, communes, scenario_snapshots, scenario_weather, forecasts,
        calibrations_by_commune,
    )

    gauge_tags = {sid: f"[Gauge {sid} {snapshots[sid].name}]" for sid in station_deltas}
    rain_tags = {
        code: f"[Rain {_fmt(delta)}mm {name}]"
        for code, (name, delta) in rain_deltas.items()
    }
    province_code_by_commune = {c.code: c.province_code for c in communes}

    deltas: list[CommuneScenarioDelta] = []
    for base, scen in zip(baseline, scenario, strict=True):
        if scen.tier.severity <= base.tier.severity:
            continue
        provenance = (
            [gauge_tags[scen.station_id]] if scen.station_id in gauge_tags else []
        )
        pcode = province_code_by_commune.get(scen.commune_code)
        if pcode in rain_tags:
            provenance.append(rain_tags[pcode])
        provenance.append(RULE_TAG)
        deltas.append(
            CommuneScenarioDelta(
                commune_code=scen.commune_code,
                commune_name_en=scen.commune_name_en,
                commune_name_kh=scen.commune_name_kh,
                province=scen.province,
                baseline_tier=base.tier,
                scenario_tier=scen.tier,
                baseline_score=base.score,
                scenario_score=scen.score,
                lead_time_hours=scen.lead_time_hours,
                drivers=scen.drivers,
                provenance=provenance,
            )
        )
    deltas.sort(
        key=lambda d: (
            -(d.scenario_tier.severity - d.baseline_tier.severity),
            -d.scenario_score,
            d.commune_code,
        )
    )

    triage = build_harvest_triage(communes, scenario, crop_stage=crop_stage)
    parts = [
        f"{snapshots[sid].name} {delta:+.2f}m" for sid, delta in station_deltas.items()
    ]
    parts += [f"{name} rain {_fmt(delta)}mm" for name, delta in rain_deltas.values()]
    execution_ms = round((time.perf_counter() - started) * 1000.0, 2)

    return ScenarioResult(
        description="; ".join(parts) if parts else "Baseline (no overrides)",
        applied_station_deltas_m=station_deltas,
        applied_province_rain_deltas_mm={
            name: delta for name, delta in rain_deltas.values()
        },
        communes_evaluated=len(scenario),
        execution_ms=execution_ms,
        baseline_counts=_counts(baseline),
        scenario_counts=_counts(scenario),
        escalated_count=len(deltas),
        top_escalations=deltas[:TOP_ESCALATIONS_LIMIT],
        harvest_triage=triage,
        provenance_tags=[*gauge_tags.values(), *rain_tags.values(), RULE_TAG],
        scenario_risks=[ScenarioMapRow.from_risk(r) for r in scenario],
    )
