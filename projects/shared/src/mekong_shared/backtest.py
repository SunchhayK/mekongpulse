"""Historical backtest: replay daily gauge levels through the risk classifier.

Replays one water level per station per day through the production
`SpatialRiskClassifier` and scores the resulting commune tiers against a
ground-truth list of flooded communes (NCDM affected-commune lists or a
Sentinel-1 flood extent). Weather is not replayed: rain rules stay inactive,
so the score measures the river-stage and elevation rules only.

Scoring per minimum tier (ADVISORY+, WARNING+, DANGER+):
- hit: the commune reached the tier on some day in
  [flood_date - max_lead_days, flood_date]; lead = days before the flood date
- miss: a flooded commune with no such day
- false alarm: a commune that reached the tier but is not in the truth list
- hit rate = hits / flooded communes that were replayed
- false-alarm ratio = false alarms / communes that reached the tier
- false-alarm rate = false alarms / replayed communes not in the truth list

`to_verification_inputs` converts the same data into the alert/field-report
shape used by `verification.compute_verification_summary`, so the backtest can
be cross-checked against the production calibration path.
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from .models import (
    Commune,
    FieldReport,
    FieldReportStatus,
    RiskTier,
    SentinelAlert,
    StationSnapshot,
    WeatherSnapshot,
)
from .risk import SpatialRiskClassifier
from .stations import StationConfig

SCORED_TIERS: tuple[RiskTier, ...] = (RiskTier.ADVISORY, RiskTier.WARNING, RiskTier.DANGER)
ICT = timezone(timedelta(hours=7))


@dataclass(frozen=True)
class GroundTruthFlood:
    commune_code: str
    flood_date: date
    source: str = ""


@dataclass(frozen=True)
class DailyTier:
    commune_code: str
    day: date
    tier: RiskTier


@dataclass
class TierScore:
    min_tier: RiskTier
    max_lead_days: int
    replayed: int
    flooded: int
    hits: int
    misses: int
    warned: int
    false_alarms: int
    non_flooded: int
    lead_days: list[int] = field(default_factory=list)
    truth_not_replayed: list[str] = field(default_factory=list)

    @property
    def hit_rate(self) -> float | None:
        return round(self.hits / self.flooded, 4) if self.flooded else None

    @property
    def false_alarm_ratio(self) -> float | None:
        return round(self.false_alarms / self.warned, 4) if self.warned else None

    @property
    def false_alarm_rate(self) -> float | None:
        return round(self.false_alarms / self.non_flooded, 4) if self.non_flooded else None

    @property
    def median_lead_days(self) -> float | None:
        return float(statistics.median(self.lead_days)) if self.lead_days else None

    def as_dict(self) -> dict:
        return {
            "min_tier": self.min_tier.value,
            "max_lead_days": self.max_lead_days,
            "replayed_communes": self.replayed,
            "flooded_replayed": self.flooded,
            "hits": self.hits,
            "misses": self.misses,
            "warned_communes": self.warned,
            "false_alarms": self.false_alarms,
            "non_flooded_replayed": self.non_flooded,
            "hit_rate": self.hit_rate,
            "false_alarm_ratio": self.false_alarm_ratio,
            "false_alarm_rate": self.false_alarm_rate,
            "median_lead_days": self.median_lead_days,
            "truth_not_replayed": len(self.truth_not_replayed),
        }


def _by_commune(daily: Iterable[DailyTier]) -> dict[str, list[DailyTier]]:
    out: dict[str, list[DailyTier]] = defaultdict(list)
    for row in daily:
        out[row.commune_code].append(row)
    for rows in out.values():
        rows.sort(key=lambda r: r.day)
    return out


def score_backtest(
    daily: Iterable[DailyTier],
    truth: list[GroundTruthFlood],
    *,
    min_tier: RiskTier,
    max_lead_days: int = 14,
) -> TierScore:
    """Score replayed daily tiers against ground truth for one minimum tier."""
    rows = _by_commune(daily)
    flood_date: dict[str, date] = {}
    for t in truth:  # earliest reported flood date per commune
        if t.commune_code not in flood_date or t.flood_date < flood_date[t.commune_code]:
            flood_date[t.commune_code] = t.flood_date

    warned = {code for code, rs in rows.items() if any(r.tier.at_least(min_tier) for r in rs)}
    flooded_replayed = [code for code in flood_date if code in rows]

    hits = 0
    lead_days: list[int] = []
    for code in flooded_replayed:
        fd = flood_date[code]
        window_start = fd - timedelta(days=max_lead_days)
        first = next(
            (r for r in rows[code] if window_start <= r.day <= fd and r.tier.at_least(min_tier)),
            None,
        )
        if first is not None:
            hits += 1
            lead_days.append((fd - first.day).days)

    false_alarms = len(warned - set(flood_date))
    return TierScore(
        min_tier=min_tier,
        max_lead_days=max_lead_days,
        replayed=len(rows),
        flooded=len(flooded_replayed),
        hits=hits,
        misses=len(flooded_replayed) - hits,
        warned=len(warned),
        false_alarms=false_alarms,
        non_flooded=len(set(rows) - set(flood_date)),
        lead_days=lead_days,
        truth_not_replayed=sorted(code for code in flood_date if code not in rows),
    )


def score_all_tiers(
    daily: Iterable[DailyTier],
    truth: list[GroundTruthFlood],
    *,
    max_lead_days: int = 14,
) -> dict[RiskTier, TierScore]:
    rows = list(daily)
    return {
        tier: score_backtest(rows, truth, min_tier=tier, max_lead_days=max_lead_days)
        for tier in SCORED_TIERS
    }


def to_verification_inputs(
    daily: Iterable[DailyTier],
    truth: list[GroundTruthFlood],
    *,
    min_tier: RiskTier = RiskTier.WARNING,
) -> tuple[list[SentinelAlert], list[FieldReport]]:
    """One alert per upward crossing into `min_tier`+, one WATER_REACHED report per flood."""
    alerts: list[SentinelAlert] = []
    for code, rs in _by_commune(daily).items():
        above = False
        for r in rs:
            now_above = r.tier.at_least(min_tier)
            if now_above and not above:
                alerts.append(
                    SentinelAlert(
                        commune_id=code,
                        risk_tier=r.tier,
                        directive_title="backtest",
                        bulletin_text="backtest",
                        dispatched_at=datetime.combine(r.day, time(0, 0), tzinfo=ICT),
                    )
                )
            above = now_above
    reports = [
        FieldReport(
            id=f"truth-{t.commune_code}-{t.flood_date.isoformat()}",
            commune_code=t.commune_code,
            status=FieldReportStatus.WATER_REACHED,
            source=t.source or "ground_truth",
            reported_at=datetime.combine(t.flood_date, time(12, 0), tzinfo=ICT),
        )
        for t in truth
    ]
    return alerts, reports


def replay_daily_levels(
    communes: Iterable[Commune],
    stations: dict[str, StationConfig],
    levels: dict[str, dict[date, float]],
    *,
    start: date,
    end: date,
    classifier: SpatialRiskClassifier | None = None,
    weather_by_province_day: dict[str, dict[date, WeatherSnapshot]] | None = None,
) -> list[DailyTier]:
    """Classify every commune on every day its nearest gauge has a level.

    Rate of rise is the day-over-day change divided by 24 h (0 when the
    previous day is missing), which is smoother than the live 3-hour rate, so
    the RIVER_PULSE rule fires less often than it would in production. When
    `weather_by_province_day` is provided, the matching province-day
    `WeatherSnapshot` is passed to `SpatialRiskClassifier.classify` so rain and
    soil-saturation rules participate in the replay.
    """
    engine = classifier or SpatialRiskClassifier()
    out: list[DailyTier] = []
    by_station: dict[str, list[Commune]] = defaultdict(list)
    for c in communes:
        if c.nearest_station_id in stations and c.nearest_station_id in levels:
            by_station[c.nearest_station_id].append(c)

    day = start
    while day <= end:
        for station_id, members in by_station.items():
            series = levels[station_id]
            level = series.get(day)
            if level is None:
                continue
            prev = series.get(day - timedelta(days=1))
            rate = round((level - prev) / 24.0, 4) if prev is not None else 0.0
            cfg = stations[station_id]
            snapshot = StationSnapshot(
                station_id=station_id,
                name=cfg.name_en,
                river=cfg.river,
                level_m=level,
                alarm_stage_m=cfg.alarm_stage_m,
                flood_stage_m=cfg.flood_stage_m,
                rate_of_rise_m_per_hr=rate,
                recorded_at=datetime.combine(day, time(7, 0), tzinfo=ICT),
            )
            for commune in members:
                weather = (
                    weather_by_province_day.get(commune.province_code or "", {}).get(day)
                    if weather_by_province_day is not None
                    else None
                )
                tier = engine.classify(commune, snapshot, weather).tier
                out.append(DailyTier(commune.code, day, tier))
        day += timedelta(days=1)
    return out


_FFW_ROW = re.compile(r"\{([^{}]*)\}")
_FFW_PAIR = re.compile(r'([A-Za-z_0-9]+)\s*:\s*"?([^,"]*)"?')


def parse_ffw_wet_series(text: str) -> dict[int, dict[date, float]]:
    """Parse an MRC FFW `fetchwet_new.php` payload into {year: {date: level_m}}.

    Each row carries `date_gmt` (current-year calendar day) plus one column per
    historical year. A value of 0.00 is the page's missing-data marker and is
    dropped. `AV_*` (long-term average) and stage columns are ignored.
    """
    out: dict[int, dict[date, float]] = defaultdict(dict)
    for row in _FFW_ROW.findall(text):
        pairs = dict(_FFW_PAIR.findall(row))
        raw_date = pairs.pop("date_gmt", None)
        if raw_date is None:
            continue
        template = date.fromisoformat(raw_date)
        for key, raw in pairs.items():
            if not key.isdigit() or len(key) != 4:
                continue
            try:
                value = float(raw)
            except ValueError:
                continue
            if value == 0.0:
                continue
            year = int(key)
            out[year][template.replace(year=year)] = value
    return dict(out)
