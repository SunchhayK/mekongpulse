#!/usr/bin/env python3
"""Replay historical MRC FFW river levels + Open-Meteo archive rainfall through SpatialRiskClassifier.

Standalone companion to `projects/scripts/backtest.py` (which stays river-only).
Fetches Open-Meteo Historical Archive daily precipitation (`precipitation_sum`)
and hourly soil moisture (`soil_moisture_0_to_7cm`, `soil_moisture_7_to_28cm`)
at the mean commune centroid of every province represented in the FFW-mapped
communes, caches the raw JSON outside the repository, builds per-province-day
`WeatherSnapshot` objects using forward 48h (`[day, day+1]`) and 7d
(`[day, day+6]`) realized precipitation (perfect-foresight forecast proxy),
and scores the unmodified production `SpatialRiskClassifier` against ground
truth.

Example (run from `projects/shared` so `mekong_shared` is importable):
  cd projects/shared
  uv run python ../scripts/backtest_rain.py \
      --levels /tmp/ffw_levels.csv \
      --start 2026-06-01 --end 2026-10-31 \
      --cache /tmp/openmeteo_archive_2026.json \
      --truth ../../docs/evidence/backtest-runs/truth-sentinel1-2026.csv \
      --json ../../docs/evidence/backtest-runs/scored-2026-sentinel1-river-rain.json

Controlled experiment (`--decouple-pluvial`, script-only, risk.py untouched):
wraps the production classifier and lifts a commune to at least WARNING when
the pluvial rule that risk.py gates on `river_near_1_5m` would fire anyway:
  flash     forward-7d max 24h rain >= RAIN_FLASH_24H_MM (80 mm)
  flash_7d  flash, or 7d rain >= RAIN_HEAVY_7D_MM (x0.85 when saturated)
This measures what removing the river-proximity gate would do before anyone
changes risk.py.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time as time_mod
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from mekong_shared.backtest import (
    ICT,
    GroundTruthFlood,
    replay_daily_levels,
    score_all_tiers,
    to_verification_inputs,
)
from mekong_shared.config import PROJECTS_ROOT
from mekong_shared.models import (
    CommuneRisk,
    DailyWeatherPoint,
    RiskTier,
    WeatherSnapshot,
)
from mekong_shared.risk import (
    RAIN_FLASH_24H_MM,
    RAIN_HEAVY_7D_MM,
    SATURATED_RAIN_MULTIPLIER,
    SpatialRiskClassifier,
    _is_saturated_catchment,
)
from mekong_shared.spatial import Gazetteer
from mekong_shared.stations import load_stations
from mekong_shared.verification import compute_verification_summary

DATA_DIR = PROJECTS_ROOT / "data"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
ARCHIVE_START = "2026-05-24"
ARCHIVE_END = "2026-11-08"
TIMEZONE = "Asia/Phnom_Penh"
USER_AGENT = "mekongpulse-backtest-rain/1.0"
DEFAULT_CACHE_PATH = Path(
    "/Users/ruined/.gemini/antigravity-cli/brain/"
    "057e6ece-4030-48d8-8001-32c815c5b7af/scratch/openmeteo_archive_2026.json"
)


DECOUPLE_MODES = ("flash", "flash_7d")


class PluvialDecoupledClassifier(SpatialRiskClassifier):
    """Experimental: escalate pluvial triggers to WARNING without `river_near_1_5m`."""

    def __init__(self, mode: str) -> None:
        if mode not in DECOUPLE_MODES:
            raise ValueError(f"unknown decouple mode {mode!r}")
        self.mode = mode

    def classify(self, commune, station, weather, **kwargs) -> CommuneRisk:  # type: ignore[override]
        risk = super().classify(commune, station, weather, **kwargs)
        if weather is None or risk.tier.at_least(RiskTier.WARNING):
            return risk
        max24_7d = (
            weather.max_rain_24h_7d_mm
            if weather.max_rain_24h_7d_mm is not None
            else weather.max_rain_24h_mm
        )
        fire = max24_7d is not None and max24_7d >= RAIN_FLASH_24H_MM
        if not fire and self.mode == "flash_7d" and weather.precipitation_7d_mm is not None:
            mult = SATURATED_RAIN_MULTIPLIER if _is_saturated_catchment(weather) else 1.0
            fire = weather.precipitation_7d_mm >= RAIN_HEAVY_7D_MM * mult
        if not fire:
            return risk
        return risk.model_copy(update={"tier": RiskTier.WARNING})


def _read_levels(path: Path) -> dict[str, dict[date, float]]:
    out: dict[str, dict[date, float]] = defaultdict(dict)
    with path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            out[row["station_id"]][date.fromisoformat(row["date"])] = float(row["level_m"])
    return dict(out)


def _read_truth(path: Path) -> list[GroundTruthFlood]:
    with path.open(encoding="utf-8") as fh:
        return [
            GroundTruthFlood(
                commune_code=row["commune_code"].strip().zfill(6),
                flood_date=date.fromisoformat(row["flood_date"].strip()),
                source=(row.get("source") or "").strip(),
            )
            for row in csv.DictReader(fh)
        ]


def _fetch_province_archive(
    lat: float,
    lng: float,
    *,
    start_date: str = ARCHIVE_START,
    end_date: str = ARCHIVE_END,
) -> dict[str, Any]:
    params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lng:.4f}",
            "start_date": start_date,
            "end_date": end_date,
            "daily": "precipitation_sum",
            "hourly": "soil_moisture_0_to_7cm,soil_moisture_7_to_28cm",
            "timezone": TIMEZONE,
        }
    )
    url = f"{ARCHIVE_URL}?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed public host
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < 4:
                wait_s = 2.0 * (attempt + 1)
                print(
                    f"  HTTP {exc.code} for ({lat:.4f}, {lng:.4f}); retrying in {wait_s:.0f}s...",
                    file=sys.stderr,
                )
                time_mod.sleep(wait_s)
                continue
            raise
    raise RuntimeError(f"Failed to fetch archive for ({lat}, {lng})")


def load_or_fetch_archive(
    province_coords: dict[str, tuple[float, float]],
    cache_path: Path,
    *,
    start_date: str = ARCHIVE_START,
    end_date: str = ARCHIVE_END,
) -> dict[str, Any]:
    cache: dict[str, Any] = {}
    if cache_path.exists():
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
        if cache.get("start_date") != start_date or cache.get("end_date") != end_date:
            cache = {}

    provinces_data: dict[str, Any] = cache.get("provinces") or {}
    missing = [code for code in sorted(province_coords) if code not in provinces_data]

    if missing:
        print(
            f"Fetching Open-Meteo archive ({start_date}..{end_date}) for {len(missing)} provinces...",
            file=sys.stderr,
        )
        for idx, code in enumerate(missing):
            lat, lng = province_coords[code]
            payload = _fetch_province_archive(lat, lng, start_date=start_date, end_date=end_date)
            provinces_data[code] = {
                "province_code": code,
                "latitude": lat,
                "longitude": lng,
                "payload": payload,
            }
            print(f"  [{idx + 1}/{len(missing)}] province {code} ({lat:.4f}, {lng:.4f})", file=sys.stderr)
            if idx + 1 < len(missing):
                time_mod.sleep(0.35)

        cache = {
            "api": ARCHIVE_URL,
            "start_date": start_date,
            "end_date": end_date,
            "timezone": TIMEZONE,
            "provinces": provinces_data,
        }
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
        print(f"Cached raw Open-Meteo archive -> {cache_path}", file=sys.stderr)
    else:
        print(f"Using cached Open-Meteo archive ({len(provinces_data)} provinces) <- {cache_path}", file=sys.stderr)

    return cache


def _daily_mean_soil_moisture(
    times: list[str],
    values: list[float | None],
) -> dict[date, float]:
    buckets: dict[date, list[float]] = defaultdict(list)
    for ts, val in zip(times, values):
        if val is None or not ts:
            continue
        day = date.fromisoformat(str(ts)[:10])
        buckets[day].append(float(val))
    return {d: sum(vs) / len(vs) for d, vs in buckets.items() if vs}


def build_weather_by_province_day(
    archive: dict[str, Any],
    *,
    start: date,
    end: date,
) -> dict[str, dict[date, WeatherSnapshot]]:
    out: dict[str, dict[date, WeatherSnapshot]] = {}
    for code, entry in sorted((archive.get("provinces") or {}).items()):
        lat = float(entry["latitude"])
        lng = float(entry["longitude"])
        payload = entry["payload"]

        daily = payload.get("daily") or {}
        daily_times = daily.get("time") or []
        daily_sums = daily.get("precipitation_sum") or []
        precip_by_day: dict[date, float] = {
            date.fromisoformat(d): float(v or 0.0)
            for d, v in zip(daily_times, daily_sums)
        }

        hourly = payload.get("hourly") or {}
        hourly_times = hourly.get("time") or []
        sm_surface_by_day = _daily_mean_soil_moisture(
            hourly_times, hourly.get("soil_moisture_0_to_7cm") or []
        )
        sm_deep_by_day = _daily_mean_soil_moisture(
            hourly_times, hourly.get("soil_moisture_7_to_28cm") or []
        )

        prov_map: dict[date, WeatherSnapshot] = {}
        day = start
        while day <= end:
            window_2d = [precip_by_day.get(day + timedelta(days=k), 0.0) for k in range(2)]
            window_7d = [precip_by_day.get(day + timedelta(days=k), 0.0) for k in range(7)]

            rain_48h = round(sum(window_2d), 1)
            rain_7d = round(sum(window_7d), 1)
            max_24h = round(max(window_2d), 1)
            max_24h_7d = round(max(window_7d), 1)

            # Match weather.py: volumetric soil moisture (m3/m3) * 100, capped at 100%.
            surf_raw = sm_surface_by_day.get(day, 0.0)
            deep_raw = sm_deep_by_day.get(day, surf_raw)
            soil_pct = min(round(surf_raw * 100.0, 1), 100.0)
            deep_soil_pct = min(round(deep_raw * 100.0, 1), 100.0)

            daily_forecast = [
                DailyWeatherPoint(
                    forecast_date=day + timedelta(days=k),
                    precipitation_mm=round(window_7d[k], 1),
                )
                for k in range(7)
            ]

            prov_map[day] = WeatherSnapshot(
                province_code=code,
                latitude=lat,
                longitude=lng,
                precipitation_48h_mm=rain_48h,
                precipitation_7d_mm=rain_7d,
                max_rain_24h_mm=max_24h,
                max_rain_24h_7d_mm=max_24h_7d,
                soil_moisture_pct=soil_pct,
                deep_soil_moisture_pct=deep_soil_pct,
                fetched_at=datetime.combine(day, time(7, 0), tzinfo=ICT),
                forecast_days=7,
                daily_forecast=daily_forecast,
                ensemble_sources=["open_meteo_archive"],
            )
            day += timedelta(days=1)

        out[code] = prov_map
    return out


def build_report(
    *,
    levels_path: str,
    start: date,
    end: date,
    levels: dict[str, dict[date, float]],
    stations: dict[str, Any],
    communes: list[Any],
    daily: list[Any],
    province_codes: list[str],
    truth_path: str | None,
    max_lead_days: int,
    decouple_pluvial: str | None = None,
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "window": [start.isoformat(), end.isoformat()],
        "mode": (
            f"river_plus_rain_decoupled_{decouple_pluvial}" if decouple_pluvial else "river_plus_rain"
        ),
        "decouple_pluvial": decouple_pluvial,
        "note": (
            "Replayed with Open-Meteo Historical Archive daily precipitation "
            "(precipitation_sum) and hourly soil moisture (0-7cm, 7-28cm) for the "
            f"{len(province_codes)} provinces covering the FFW-mapped communes. "
            "Forward 48h ([day, day+1]) and 7d ([day, day+6]) precipitation sums "
            "and daily peaks are computed from realized archive rainfall, mimicking "
            "a perfect-foresight 48h/7d forecast as production WeatherSnapshot "
            "expects (an upper bound on forecast-driven rain skill relative to "
            "operational NWP forecasts). "
            + (
                "EXPERIMENT: production rules wrapped by PluvialDecoupledClassifier "
                f"(mode={decouple_pluvial}); risk.py itself is unchanged."
                if decouple_pluvial
                else "Production SpatialRiskClassifier rules were scored unmodified."
            )
        ),
        "levels_file": levels_path,
        "weather_source": {
            "api": ARCHIVE_URL,
            "archive_range": [ARCHIVE_START, ARCHIVE_END],
            "timezone": TIMEZONE,
            "provinces_fetched": len(province_codes),
            "province_codes": province_codes,
        },
        "stations_with_data": sorted(levels),
        "communes_in_gazetteer": len(communes),
        "communes_replayed": len({d.commune_code for d in daily}),
        "commune_days": len(daily),
        "commune_days_by_tier": dict(Counter(d.tier.value for d in daily)),
        "station_peak": {},
    }
    for sid, series in sorted(levels.items()):
        in_window = {d: v for d, v in series.items() if start <= d <= end}
        if not in_window or sid not in stations:
            continue
        peak_day = max(in_window, key=in_window.get)
        cfg = stations[sid]
        report["station_peak"][sid] = {
            "name": cfg.name_en,
            "days": len(in_window),
            "peak_m": in_window[peak_day],
            "peak_day": peak_day.isoformat(),
            "alarm_m": cfg.alarm_stage_m,
            "flood_m": cfg.flood_stage_m,
            "days_at_or_above_alarm": sum(1 for v in in_window.values() if v >= cfg.alarm_stage_m),
        }
    warned_by_tier: dict[str, set[str]] = defaultdict(set)
    for d in daily:
        for tier in (RiskTier.WARNING, RiskTier.DANGER):
            if d.tier.at_least(tier):
                warned_by_tier[tier.value].add(d.commune_code)
    report["communes_ever_at_or_above"] = {k: len(v) for k, v in warned_by_tier.items()}

    if truth_path:
        truth = [t for t in _read_truth(Path(truth_path)) if start <= t.flood_date <= end]
        scores = score_all_tiers(daily, truth, max_lead_days=max_lead_days)
        report["truth_file"] = truth_path
        report["truth_communes_in_window"] = len({t.commune_code for t in truth})
        report["scores"] = {tier.value: s.as_dict() for tier, s in scores.items()}
        alerts, reports = to_verification_inputs(daily, truth)
        summary = compute_verification_summary(
            alerts, reports, match_window_hours=max_lead_days * 24.0
        )
        report["verification_py"] = {
            "precision": summary.precision,
            "recall": summary.recall,
            "true_positives": summary.true_positives,
            "false_positives_from_no_water_reports": summary.false_positives,
            "false_negatives": summary.false_negatives,
        }
    else:
        report["scores"] = None

    return report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--levels", required=True, help="MRC FFW daily levels CSV")
    parser.add_argument("--start", default="2026-06-01")
    parser.add_argument("--end", default="2026-10-31")
    parser.add_argument("--cache", default=str(DEFAULT_CACHE_PATH))
    parser.add_argument("--max-lead-days", type=int, default=14)
    parser.add_argument(
        "--truth",
        action="append",
        default=[],
        help="Ground-truth CSV (may be repeated; pair 1:1 with --json)",
    )
    parser.add_argument(
        "--json",
        action="append",
        default=[],
        help="Output JSON path (may be repeated; pair 1:1 with --truth)",
    )
    parser.add_argument(
        "--decouple-pluvial",
        choices=DECOUPLE_MODES,
        default=None,
        help="Experimental: escalate pluvial rules to WARNING without river_near_1_5m",
    )
    args = parser.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    levels = _read_levels(Path(args.levels))
    stations = load_stations(str(DATA_DIR))
    gazetteer = Gazetteer(DATA_DIR)
    communes = gazetteer.all_communes()
    all_province_points = gazetteer.province_points()

    mapped_province_codes = sorted(
        {
            c.province_code
            for c in communes
            if c.nearest_station_id in stations
            and c.nearest_station_id in levels
            and c.province_code
        }
    )
    province_coords = {
        code: all_province_points[code]
        for code in mapped_province_codes
        if code in all_province_points
    }
    print(
        f"FFW-mapped provinces: {len(province_coords)} ({', '.join(sorted(province_coords))})",
        file=sys.stderr,
    )

    archive = load_or_fetch_archive(province_coords, Path(args.cache))
    weather_by_province_day = build_weather_by_province_day(archive, start=start, end=end)

    daily = replay_daily_levels(
        communes,
        stations,
        levels,
        start=start,
        end=end,
        classifier=PluvialDecoupledClassifier(args.decouple_pluvial) if args.decouple_pluvial else None,
        weather_by_province_day=weather_by_province_day,
    )

    truths = args.truth or [None]
    outputs = args.json
    if outputs and len(outputs) != len(truths):
        parser.error("--json count must match --truth count")

    for idx, truth_path in enumerate(truths):
        report = build_report(
            levels_path=str(args.levels),
            start=start,
            end=end,
            levels=levels,
            stations=stations,
            communes=communes,
            daily=daily,
            province_codes=sorted(province_coords),
            truth_path=truth_path,
            max_lead_days=args.max_lead_days,
            decouple_pluvial=args.decouple_pluvial,
        )
        text = json.dumps(report, indent=2, ensure_ascii=False)
        if outputs:
            out_path = Path(outputs[idx])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(text + "\n", encoding="utf-8")
            print(f"Wrote {out_path}", file=sys.stderr)
        else:
            print(text)


if __name__ == "__main__":
    main()
