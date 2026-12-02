#!/usr/bin/env python3
"""Replay historical gauge levels through the MekongPulse risk classifier.

Subcommands (run from projects/shared so `mekong_shared` is importable):

  fetch-ffw     Download MRC FFW wet-season (1 Jun - 31 Oct) daily levels for
                the 7 Cambodian mainstream gauges the FFW page publishes and
                write a levels CSV for the requested years.
  fetch-recent  Download the last ~30 days of 15-minute MRC telemetry for all
                11 roster gauges and keep the last reading of each local day.
  run           Replay a levels CSV day by day through SpatialRiskClassifier
                and, when a ground-truth CSV is given, score hit rate,
                false-alarm ratio/rate and median lead time per tier.
  compare-baselines
                Score MekongPulse against three pre-registered baselines
                (raw MRC alarm stage, Aug-Sep seasonal calendar, province
                SAR persistence) over the same communes and truth.

Examples:
  cd projects/shared
  uv run python ../scripts/backtest.py fetch-ffw --years 2022 2026 --out /tmp/ffw_levels.csv
  uv run python ../scripts/backtest.py run --levels /tmp/ffw_levels.csv \
      --start 2026-09-01 --end 2026-10-31 --truth ../data/backtest/truth.csv --json /tmp/bt.json
  uv run python ../scripts/backtest.py compare-baselines --levels /tmp/ffw_levels.csv \
      --start 2026-06-01 --end 2026-10-31 \
      --truth ../../docs/evidence/backtest-runs/truth-sentinel1-2026.csv \
      --json ../../docs/evidence/backtest-runs/baselines-2026-sentinel1.json

CSV formats:
  levels: station_id,date,level_m,source         (date = local ICT day)
  truth:  commune_code,flood_date,source         (first day water reached the commune)

Weather is not replayed (rain rules stay off). See docs/evidence/backtest.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from mekong_shared.backtest import (
    ICT,
    GroundTruthFlood,
    compare_baselines,
    parse_ffw_wet_series,
    replay_daily_levels,
    score_all_tiers,
    to_verification_inputs,
)
from mekong_shared.config import PROJECTS_ROOT
from mekong_shared.models import RiskTier
from mekong_shared.risk import (
    ELEVATION_ESCALATION_ALARM_MARGIN_M,
    SpatialRiskClassifier,
    _in_river_watershed,
)
from mekong_shared.spatial import Gazetteer
from mekong_shared.stations import load_stations
from mekong_shared.verification import compute_verification_summary

DATA_DIR = PROJECTS_ROOT / "data"
FFW_URL = "https://ffw.mrcmekong.org/fetchwet_new.php?StCode={code}"
MRC_RECENT_URL = "https://api.mrcmekong.org/api/v1/time-series/telemetry/recent/measurement/{sid}"
# MRC FFW station codes -> MRC telemetry ids used in data/stations.json.
FFW_TO_MRC = {
    "STR": "014501",  # Stung Treng
    "KRA": "014901",  # Kratie
    "KOM": "019802",  # Kompong Cham
    "NEA": "019806",  # Neak Luong
    "PRE": "020102",  # Prek Kdam (Tonle Sap)
    "PPB": "033401",  # Phnom Penh (Bassac) = Chaktomuk
    "KOH": "033402",  # Koh Khel (Bassac)
}
USER_AGENT = "mekongpulse-backtest/1.0"


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed public hosts
        return resp.read().decode("utf-8")


def _write_levels(path: Path, rows: list[tuple[str, date, float, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["station_id", "date", "level_m", "source"])
        for sid, day, level, src in sorted(rows):
            w.writerow([sid, day.isoformat(), f"{level:.3f}", src])
    print(f"wrote {len(rows)} rows -> {path}")


def cmd_fetch_ffw(args: argparse.Namespace) -> None:
    rows: list[tuple[str, date, float, str]] = []
    for code, sid in FFW_TO_MRC.items():
        by_year = parse_ffw_wet_series(_get(FFW_URL.format(code=code)))
        for year in args.years:
            for day, level in by_year.get(year, {}).items():
                rows.append((sid, day, level, f"mrc_ffw:{code}"))
        print(f"{code} -> {sid}: years {sorted(y for y in by_year if y in args.years)}")
    _write_levels(Path(args.out), rows)


def cmd_fetch_recent(args: argparse.Namespace) -> None:
    rows: list[tuple[str, date, float, str]] = []
    for sid in load_stations(str(DATA_DIR)):
        try:
            payload = json.loads(_get(MRC_RECENT_URL.format(sid=sid)))
        except Exception as exc:  # noqa: BLE001 - report and continue with other gauges
            print(f"{sid}: fetch failed ({exc})", file=sys.stderr)
            continue
        last_by_day: dict[date, tuple[datetime, float]] = {}
        for m in payload.get("measurements") or []:
            if m.get("w") is None or m.get("d") is None:
                continue
            at = datetime.fromisoformat(str(m["d"]).replace("Z", "+00:00")).astimezone(ICT)
            day = at.date()
            if day not in last_by_day or at > last_by_day[day][0]:
                last_by_day[day] = (at, float(m["w"]))
        rows.extend((sid, day, lvl, "mrc_recent") for day, (_, lvl) in last_by_day.items())
        print(f"{sid}: {len(last_by_day)} days")
    _write_levels(Path(args.out), rows)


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


def cmd_run(args: argparse.Namespace) -> None:
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    levels = _read_levels(Path(args.levels))
    stations = load_stations(str(DATA_DIR))
    communes = Gazetteer(DATA_DIR).all_communes()
    daily = replay_daily_levels(communes, stations, levels, start=start, end=end)

    report: dict = {
        "window": [start.isoformat(), end.isoformat()],
        "levels_file": str(args.levels),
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

    if args.truth:
        truth = [t for t in _read_truth(Path(args.truth)) if start <= t.flood_date <= end]
        scores = score_all_tiers(daily, truth, max_lead_days=args.max_lead_days)
        report["truth_file"] = str(args.truth)
        report["truth_communes_in_window"] = len({t.commune_code for t in truth})
        report["scores"] = {tier.value: s.as_dict() for tier, s in scores.items()}
        alerts, reports = to_verification_inputs(daily, truth)
        summary = compute_verification_summary(
            alerts, reports, match_window_hours=args.max_lead_days * 24.0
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
        report["note"] = "No ground truth given: tier counts only, no hit/false-alarm rates."

    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.json:
        Path(args.json).write_text(text + "\n", encoding="utf-8")


def cmd_compare_baselines(args: argparse.Namespace) -> None:
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    levels = _read_levels(Path(args.levels))
    stations = load_stations(str(DATA_DIR))
    communes = Gazetteer(DATA_DIR).all_communes()
    daily = replay_daily_levels(communes, stations, levels, start=start, end=end)
    truth = [t for t in _read_truth(Path(args.truth)) if start <= t.flood_date <= end]
    # Seasonal calendar fires on the river-stage domain risk.py uses
    # (non-coastal, within 80 km of the gauge).
    active_codes = {c.code for c in communes if _in_river_watershed(c)}
    scores = compare_baselines(
        daily,
        communes,
        truth,
        levels,
        stations,
        start_date=start,
        end_date=end,
        max_lead_days=args.max_lead_days,
        active_codes=active_codes,
        persistence_window_days=args.persistence_window_days,
    )
    report = {
        "window": [start.isoformat(), end.isoformat()],
        "levels_file": str(args.levels),
        "truth_file": str(args.truth),
        "truth_communes_in_window": len({t.commune_code for t in truth}),
        "max_lead_days": args.max_lead_days,
        "baseline_definitions": {
            "raw_mrc_alarm": "WARNING on days the nearest gauge daily level >= alarm_stage_m; "
            "no elevation, rise-rate, rain or watershed rules",
            "seasonal_calendar": "WARNING for every river-watershed commune (non-coastal, "
            "<= 80 km from gauge) on every day 08-01..09-30",
            "persistence": f"WARNING on day d if any commune in the same province had a SAR "
            f"onset f with f < d <= f + {args.persistence_window_days}; truth strictly before d only",
        },
        "scores": {name: s.as_dict() for name, s in scores.items()},
    }
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.json:
        Path(args.json).write_text(text + "\n", encoding="utf-8")


_TIER_TO_INT: dict[RiskTier, int] = {
    RiskTier.NORMAL: 0,
    RiskTier.ADVISORY: 1,
    RiskTier.WARNING: 2,
    RiskTier.DANGER: 3,
}


def cmd_export_replay(args: argparse.Namespace) -> None:
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    levels = _read_levels(Path(args.levels))
    stations = load_stations(str(DATA_DIR))
    communes = Gazetteer(DATA_DIR).all_communes()
    classifier = SpatialRiskClassifier()
    daily = replay_daily_levels(
        communes, stations, levels, start=start, end=end, classifier=classifier
    )

    dates: list[str] = []
    date_to_idx: dict[date, int] = {}
    cur = start
    while cur <= end:
        date_to_idx[cur] = len(dates)
        dates.append(cur.isoformat())
        cur += timedelta(days=1)

    sar_flood_idx_by_code: dict[str, int] = {}
    if args.truth:
        for t in _read_truth(Path(args.truth)):
            if start <= t.flood_date <= end:
                idx = date_to_idx[t.flood_date]
                prev = sar_flood_idx_by_code.get(t.commune_code)
                if prev is None or idx < prev:
                    sar_flood_idx_by_code[t.commune_code] = idx

    by_commune: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for row in daily:
        by_commune[row.commune_code].append((date_to_idx[row.day], _TIER_TO_INT[row.tier]))

    commune_by_code = {c.code: c for c in communes}
    commune_entries: list[dict] = []
    for code in sorted(by_commune):
        c = commune_by_code[code]
        if c.lat is None or c.lng is None or c.nearest_station_id is None:
            continue
        pairs = sorted(by_commune[code])
        changes: list[list[int]] = []
        last_tier = 0
        for day_idx, tier_int in pairs:
            if tier_int != last_tier:
                changes.append([day_idx, tier_int])
                last_tier = tier_int
        commune_entries.append(
            {
                "code": c.code,
                "name_en": c.name_en,
                "name_kh": c.name_kh,
                "province": c.province_en or "",
                "lat": round(c.lat, 5),
                "lng": round(c.lng, 5),
                "station_id": c.nearest_station_id,
                "sar_flood_idx": sar_flood_idx_by_code.get(c.code),
                "changes": changes,
            }
        )

    # Derived daily station metrics ONLY (never raw MRC level_m values).
    station_entries: list[dict] = []
    for sid in sorted(levels):
        cfg = stations.get(sid)
        if cfg is None:
            continue
        series = levels[sid]
        pct_of_alarm: list[float | None] = []
        status_list: list[str | None] = []
        cur = start
        while cur <= end:
            lvl = series.get(cur)
            if lvl is None:
                pct_of_alarm.append(None)
                status_list.append(None)
            else:
                pct_of_alarm.append(round(lvl / cfg.alarm_stage_m * 100.0, 1))
                if lvl >= cfg.alarm_stage_m:
                    status_list.append("above_alarm")
                elif lvl >= cfg.alarm_stage_m - ELEVATION_ESCALATION_ALARM_MARGIN_M:
                    status_list.append("near_alarm")
                else:
                    status_list.append("below_alarm")
            cur += timedelta(days=1)
        station_entries.append(
            {
                "id": cfg.id,
                "name_en": cfg.name_en,
                "name_kh": cfg.name_kh or cfg.name_en,
                "lat": round(cfg.lat, 5),
                "lng": round(cfg.lng, 5),
                "pct_of_alarm": pct_of_alarm,
                "status": status_list,
            }
        )

    payload = {
        "meta": {
            "window": [start.isoformat(), end.isoformat()],
            "max_lead_days": args.max_lead_days,
            "replayed_communes": len(commune_entries),
            "sar_flooded_communes": sum(
                1 for c in commune_entries if c["sar_flood_idx"] is not None
            ),
        },
        "dates": dates,
        "stations": station_entries,
        "communes": commune_entries,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    out_path.write_text(serialized + "\n", encoding="utf-8")
    print(
        f"exported replay -> {out_path} "
        f"({len(dates)} days, {len(commune_entries)} communes, "
        f"{len(station_entries)} stations, {len(serialized.encode('utf-8'))} bytes)"
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("fetch-ffw", help="download MRC FFW wet-season daily levels")
    p.add_argument("--years", type=int, nargs="+", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_fetch_ffw)

    p = sub.add_parser("fetch-recent", help="download ~30 days of MRC telemetry (daily last reading)")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_fetch_recent)

    p = sub.add_parser("run", help="replay levels and score against ground truth")
    p.add_argument("--levels", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--truth")
    p.add_argument("--max-lead-days", type=int, default=14)
    p.add_argument("--json")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("compare-baselines", help="score MekongPulse vs pre-registered baselines")
    p.add_argument("--levels", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--truth", required=True)
    p.add_argument("--max-lead-days", type=int, default=14)
    p.add_argument("--persistence-window-days", type=int, default=12)
    p.add_argument("--json")
    p.set_defaults(func=cmd_compare_baselines)

    p = sub.add_parser("export-replay", help="export compact static replay JSON for the web dashboard")
    p.add_argument("--levels", default="/tmp/ffw_levels.csv")
    p.add_argument("--start", default="2026-06-01")
    p.add_argument("--end", default="2026-10-31")
    p.add_argument("--truth")
    p.add_argument("--max-lead-days", type=int, default=14)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_export_replay)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
