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
- precision = hits / warned (strict: only in-window early warnings count)
- spatial precision = (hits + post-onset confirmed) / warned
- CSI = hits / (hits + false alarms + misses)  (TP / (TP + FP + FN))
- F1 = harmonic mean of precision and hit rate

Two-tier confirmation split of flooded communes that reached the tier:
- early warning (pre-flood): a hit, first reached the tier 0..max_lead_days
  before the SAR onset date
- post-onset confirmed (OBSERVED): never reached the tier inside the lead
  window but did on a day after the SAR onset date (water already visible)
- early outside window: reached the tier only more than max_lead_days before
  onset (neither a hit nor post-onset)

Pre-registered baselines (`score_raw_mrc_alarm_baseline`,
`score_seasonal_calendar_baseline`, `score_persistence_baseline`) emit binary
WARNING/NORMAL daily rows over the same commune universe and reuse
`score_backtest`, so every metric above is directly comparable.

`to_verification_inputs` converts the same data into the alert/field-report
shape used by `verification.compute_verification_summary`, so the backtest can
be cross-checked against the production calibration path.
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping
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
    post_onset_confirmed: int = 0
    early_outside_window: int = 0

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

    @property
    def precision(self) -> float | None:
        """Strict precision: in-window early warnings / communes that reached the tier."""
        return round(self.hits / self.warned, 4) if self.warned else None

    @property
    def spatial_precision(self) -> float | None:
        """(Early warnings + post-onset confirmed) / communes that reached the tier."""
        return (
            round((self.hits + self.post_onset_confirmed) / self.warned, 4) if self.warned else None
        )

    @property
    def csi(self) -> float | None:
        """Critical Success Index = TP / (TP + FP + FN) = hits / (hits + false alarms + misses)."""
        denom = self.hits + self.false_alarms + self.misses
        return round(self.hits / denom, 4) if denom else None

    @property
    def f1(self) -> float | None:
        """Harmonic mean of strict precision and hit rate."""
        if not self.warned or not self.flooded:
            return None
        p, r = self.hits / self.warned, self.hits / self.flooded
        return round(2 * p * r / (p + r), 4) if (p + r) else 0.0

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
            "precision": self.precision,
            "spatial_precision": self.spatial_precision,
            "csi": self.csi,
            "f1": self.f1,
            "confirmation_split": {
                "early_warning_pre_flood": self.hits,
                "post_onset_confirmed_observed": self.post_onset_confirmed,
                "early_outside_window": self.early_outside_window,
            },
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
    post_onset = 0
    early_outside = 0
    lead_days: list[int] = []
    for code in flooded_replayed:
        fd = flood_date[code]
        window_start = fd - timedelta(days=max_lead_days)
        flagged_days = [r.day for r in rows[code] if r.tier.at_least(min_tier)]
        first = next((d for d in flagged_days if window_start <= d <= fd), None)
        if first is not None:
            hits += 1
            lead_days.append((fd - first).days)
        elif any(d > fd for d in flagged_days):
            post_onset += 1
        elif flagged_days:
            early_outside += 1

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
        post_onset_confirmed=post_onset,
        early_outside_window=early_outside,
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


# --- pre-registered baselines ----------------------------------------------
# Each baseline emits one binary DailyTier row (WARNING when it fires, NORMAL
# otherwise) per commune per day and is scored with `score_backtest` at
# WARNING+, so hit rate, FAR, CSI and the two-tier split mean the same thing
# as for MekongPulse.

BASELINE_FLAG_TIER = RiskTier.WARNING


def _days(start_date: date, end_date: date) -> list[date]:
    return [start_date + timedelta(days=k) for k in range((end_date - start_date).days + 1)]


def raw_mrc_alarm_daily(
    levels_by_station: Mapping[str, Mapping[date, float]],
    communes: Iterable[Commune],
    stations: Mapping[str, StationConfig],
    *,
    start_date: date,
    end_date: date,
) -> list[DailyTier]:
    """Flag a commune on days its nearest gauge's daily level >= alarm stage.

    No elevation, rise-rate, rain or watershed rules. Rows exist only on days
    the gauge has a level (same universe as `replay_daily_levels`).
    """
    out: list[DailyTier] = []
    members = [
        c
        for c in communes
        if c.nearest_station_id in stations and c.nearest_station_id in levels_by_station
    ]
    for day in _days(start_date, end_date):
        for c in members:
            level = levels_by_station[c.nearest_station_id].get(day)
            if level is None:
                continue
            alarm = stations[c.nearest_station_id].alarm_stage_m
            tier = BASELINE_FLAG_TIER if level >= alarm else RiskTier.NORMAL
            out.append(DailyTier(c.code, day, tier))
    return out


def seasonal_calendar_daily(
    communes: Iterable[Commune],
    *,
    start_date: date,
    end_date: date,
    peak_start: str = "08-01",
    peak_end: str = "09-30",
    active_codes: set[str] | None = None,
) -> list[DailyTier]:
    """Flag every active commune on every day inside the peak-monsoon window (MM-DD, inclusive)."""
    out: list[DailyTier] = []
    codes = [c.code for c in communes]
    for day in _days(start_date, end_date):
        md = day.strftime("%m-%d")
        in_peak = peak_start <= md <= peak_end
        for code in codes:
            fire = in_peak and (active_codes is None or code in active_codes)
            out.append(DailyTier(code, day, BASELINE_FLAG_TIER if fire else RiskTier.NORMAL))
    return out


def persistence_daily(
    communes: Iterable[Commune],
    truth: list[GroundTruthFlood],
    *,
    start_date: date,
    end_date: date,
    window_days: int = 12,
) -> list[DailyTier]:
    """Province persistence: flag a commune on day d if any commune in its province
    had a SAR onset f with f < d <= f + window_days.

    Uses only truth dates strictly before d (zero lookahead). Truth rows for
    communes outside `communes` are ignored (no province known).
    """
    commune_list = list(communes)
    province_of = {c.code: (c.province_code or "") for c in commune_list}
    onsets_by_province: dict[str, list[date]] = defaultdict(list)
    for t in truth:
        prov = province_of.get(t.commune_code)
        if prov:
            onsets_by_province[prov].append(t.flood_date)
    out: list[DailyTier] = []
    for day in _days(start_date, end_date):
        lo = day - timedelta(days=window_days)
        active = {
            prov for prov, ds in onsets_by_province.items() if any(lo <= f < day for f in ds)
        }
        for c in commune_list:
            fire = province_of[c.code] in active
            out.append(DailyTier(c.code, day, BASELINE_FLAG_TIER if fire else RiskTier.NORMAL))
    return out


def score_raw_mrc_alarm_baseline(
    levels_by_station: Mapping[str, Mapping[date, float]],
    communes: Iterable[Commune],
    truth: list[GroundTruthFlood],
    stations: Mapping[str, StationConfig],
    *,
    start_date: date,
    end_date: date,
    max_lead_days: int = 14,
) -> TierScore:
    daily = raw_mrc_alarm_daily(
        levels_by_station, communes, stations, start_date=start_date, end_date=end_date
    )
    return score_backtest(daily, truth, min_tier=BASELINE_FLAG_TIER, max_lead_days=max_lead_days)


def score_seasonal_calendar_baseline(
    communes: Iterable[Commune],
    truth: list[GroundTruthFlood],
    *,
    start_date: date,
    end_date: date,
    peak_start: str = "08-01",
    peak_end: str = "09-30",
    max_lead_days: int = 14,
    active_codes: set[str] | None = None,
) -> TierScore:
    daily = seasonal_calendar_daily(
        communes,
        start_date=start_date,
        end_date=end_date,
        peak_start=peak_start,
        peak_end=peak_end,
        active_codes=active_codes,
    )
    return score_backtest(daily, truth, min_tier=BASELINE_FLAG_TIER, max_lead_days=max_lead_days)


def score_persistence_baseline(
    communes: Iterable[Commune],
    truth: list[GroundTruthFlood],
    *,
    start_date: date,
    end_date: date,
    window_days: int = 12,
    max_lead_days: int = 14,
) -> TierScore:
    daily = persistence_daily(
        communes, truth, start_date=start_date, end_date=end_date, window_days=window_days
    )
    return score_backtest(daily, truth, min_tier=BASELINE_FLAG_TIER, max_lead_days=max_lead_days)


def compare_baselines(
    daily: Iterable[DailyTier],
    communes: Iterable[Commune],
    truth: list[GroundTruthFlood],
    levels_by_station: Mapping[str, Mapping[date, float]],
    stations: Mapping[str, StationConfig],
    *,
    start_date: date,
    end_date: date,
    max_lead_days: int = 14,
    active_codes: set[str] | None = None,
    persistence_window_days: int = 12,
) -> dict[str, TierScore]:
    """Score MekongPulse tiers and the three baselines over the same commune universe.

    The universe is the communes present in `daily` (those with gauge data).
    """
    rows = list(daily)
    universe_codes = {r.commune_code for r in rows}
    universe = [c for c in communes if c.code in universe_codes]
    kw = {"start_date": start_date, "end_date": end_date, "max_lead_days": max_lead_days}
    out: dict[str, TierScore] = {
        f"mekongpulse_{tier.value.lower()}": score_backtest(
            rows, truth, min_tier=tier, max_lead_days=max_lead_days
        )
        for tier in SCORED_TIERS
    }
    out["raw_mrc_alarm"] = score_raw_mrc_alarm_baseline(
        levels_by_station, universe, truth, stations, **kw
    )
    out["seasonal_calendar"] = score_seasonal_calendar_baseline(
        universe, truth, active_codes=active_codes, **kw
    )
    out["persistence"] = score_persistence_baseline(
        universe, truth, window_days=persistence_window_days, **kw
    )
    return out
