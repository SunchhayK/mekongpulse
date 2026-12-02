#!/usr/bin/env python3
"""Build commune-level Sentinel-1 SAR flood ground truth via Google Earth Engine.

Uses MekongPulse's exact Sentinel-1 VV flood mask from `earth_engine.py`:
  - Collection: COPERNICUS/S1_GRD, instrumentMode=IW, VV polarization
  - Speckle filter: 30 m circular focal median
  - Dry-season baseline: {year}-01-01 to {year}-04-15 median
  - Permanent water excluded: JRC/GSW1_4/GlobalSurfaceWater occurrence >= 75
  - Newly inundated pixel: win_vv < -16.0 dB AND NOT permanent_water AND (dry_vv - win_vv) > 2.5 dB

Pre-registered commune flood threshold (from `projects/analytics/gee_sar_verify.py`):
  - flood_fraction >= 0.08 (8% of commune area newly inundated)

A commune is marked flooded on the inclusive end date of the first 12-day
Sentinel-1 repeat-cycle window where its newly flooded fraction meets or
exceeds the threshold.

Can run locally (with Earth Engine configured) or piped read-only into the
`labyrinth` backend container:
  ssh labyrinth 'docker exec -i mekongpulse-server-backend-1 python3 - \
      --year 2026 --start 2026-06-01 --end 2026-10-31 --json-out -' \
      < projects/scripts/build_sar_ground_truth.py > /tmp/sar_passes_2026.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from shapely.geometry import mapping

from mekong_shared.config import PROJECTS_ROOT, Settings
from mekong_shared.earth_engine import EarthEngineService
from mekong_shared.spatial import KH_BBOX, Gazetteer

FFW_STATIONS = frozenset({"014501", "014901", "019802", "019806", "020102", "033401", "033402"})
DEFAULT_THRESHOLD = 0.08
DEFAULT_WINDOW_DAYS = 12


def _default_data_dir() -> Path:
    container_data = Path("/app/data")
    if (container_data / "commune_gazetteer_2025.json").exists():
        return container_data
    return PROJECTS_ROOT / "data"


def _build_windows(start: date, end: date, window_days: int) -> list[tuple[str, date, date, date]]:
    """Return [(band_name, win_start, win_end_exclusive, pass_date_inclusive), ...]."""
    windows: list[tuple[str, date, date, date]] = []
    cur = start
    idx = 0
    while cur <= end:
        nxt = min(cur + timedelta(days=window_days), end + timedelta(days=1))
        pass_date = nxt - timedelta(days=1)
        windows.append((f"p{idx:02d}", cur, nxt, pass_date))
        cur = nxt
        idx += 1
    return windows


def _commune_ee_feature(ee: Any, commune: Any, geom: Any | None) -> Any:
    props = {
        "commune_code": commune.code,
        "district_code": commune.district_code,
        "province_en": commune.province_en,
    }
    if geom is not None and not geom.is_empty:
        simplified = geom.simplify(0.002, preserve_topology=True)
        if not simplified.is_empty:
            ee_geom = ee.Geometry(mapping(simplified))
            return ee.Feature(ee_geom, props)
    ee_geom = ee.Geometry.Point([commune.lng, commune.lat]).buffer(3000)
    return ee.Feature(ee_geom, props)


def _reduce_chunk(
    ee: Any,
    stacked: Any,
    features: list[Any],
    *,
    scale: int,
    fallback_chunk: int = 40,
) -> list[dict[str, Any]]:
    try:
        fc = ee.FeatureCollection(features)
        res = stacked.reduceRegions(
            collection=fc,
            reducer=ee.Reducer.sum(),
            scale=scale,
            tileScale=4,
        ).getInfo()
        return [f["properties"] for f in res.get("features", [])]
    except Exception as exc:  # noqa: BLE001
        if len(features) > fallback_chunk:
            print(
                f"  chunk of {len(features)} failed at scale={scale} ({exc}); splitting into {fallback_chunk}",
                file=sys.stderr,
                flush=True,
            )
            out: list[dict[str, Any]] = []
            for i in range(0, len(features), fallback_chunk):
                out.extend(
                    _reduce_chunk(
                        ee,
                        stacked,
                        features[i : i + fallback_chunk],
                        scale=scale,
                        fallback_chunk=max(10, fallback_chunk // 2),
                    )
                )
            return out
        if scale < 100:
            print(
                f"  chunk of {len(features)} failed at scale={scale} ({exc}); retrying at scale=100",
                file=sys.stderr,
                flush=True,
            )
            return _reduce_chunk(ee, stacked, features, scale=100, fallback_chunk=fallback_chunk)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--start", default="2026-06-01")
    parser.add_argument("--end", default="2026-10-31")
    parser.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS)
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    parser.add_argument("--scale", type=int, default=60)
    parser.add_argument("--chunk-size", type=int, default=120)
    parser.add_argument("--all-communes", action="store_true")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--json-out", help="Write full per-pass JSON ('-' for stdout)")
    parser.add_argument("--csv-out", help="Write commune_code,flood_date,source CSV")
    args = parser.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    data_dir = args.data_dir or _default_data_dir()

    service = EarthEngineService(settings=Settings())
    ok, status, msg = service._ensure_initialized()
    if not ok:
        print(f"Earth Engine init failed ({status}): {msg}", file=sys.stderr)
        return 2

    import ee

    gaz = Gazetteer(data_dir)
    communes = sorted(gaz.all_communes(), key=lambda c: c.code)
    if not args.all_communes:
        communes = [c for c in communes if c.nearest_station_id in FFW_STATIONS]

    windows = _build_windows(start, end, args.window_days)
    print(
        f"SAR extraction: {len(communes)} communes, {len(windows)} windows ({start}..{end}), scale={args.scale}m",
        file=sys.stderr,
        flush=True,
    )

    kh_region = ee.Geometry.Rectangle(
        [KH_BBOX["min_lng"], KH_BBOX["min_lat"], KH_BBOX["max_lng"], KH_BBOX["max_lat"]]
    )
    s1 = (
        ee.ImageCollection("COPERNICUS/S1_GRD")
        .filterBounds(kh_region)
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
        .select("VV")
    )
    dry_s1 = s1.filterDate(f"{args.year}-01-01", f"{args.year}-04-15")
    dry_vv = dry_s1.median().focal_median(30, "circle", "meters")
    permanent_water = (
        ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0).gte(75)
    )
    pixel_area_ha = ee.Image.pixelArea().divide(10_000.0)

    bands = [pixel_area_ha.rename("total_ha")]
    for band_name, w_start, w_end, _ in windows:
        win_vv = (
            s1.filterDate(w_start.isoformat(), w_end.isoformat())
            .mosaic()
            .focal_median(30, "circle", "meters")
        )
        flood_mask = (
            win_vv.lt(-16.0)
            .And(permanent_water.Not())
            .And(dry_vv.subtract(win_vv).gt(2.5))
        )
        bands.append(pixel_area_ha.updateMask(flood_mask).unmask(0).rename(band_name))

    stacked = ee.Image.cat(bands)

    all_props: list[dict[str, Any]] = []
    total_chunks = (len(communes) + args.chunk_size - 1) // args.chunk_size
    for ci in range(total_chunks):
        batch = communes[ci * args.chunk_size : (ci + 1) * args.chunk_size]
        features = [_commune_ee_feature(ee, c, gaz._geometries.get(c.code)) for c in batch]
        print(
            f"  chunk {ci + 1}/{total_chunks} ({len(batch)} communes)...",
            file=sys.stderr,
            flush=True,
        )
        all_props.extend(_reduce_chunk(ee, stacked, features, scale=args.scale))

    records: list[dict[str, Any]] = []
    truth_rows: list[tuple[str, str, str]] = []
    source_tag = f"sentinel1_sar_gee_vv_{int(round(args.threshold * 100))}pct"

    for props in sorted(all_props, key=lambda p: str(p.get("commune_code", ""))):
        code = str(props["commune_code"])
        total_ha = float(props.get("total_ha") or 0.0)
        pass_fractions: dict[str, float] = {}
        first_flood: str | None = None
        for band_name, _, _, pass_date in windows:
            flooded_ha = float(props.get(band_name) or 0.0)
            frac = round(min(1.0, max(0.0, flooded_ha / total_ha)), 4) if total_ha > 0 else 0.0
            pass_iso = pass_date.isoformat()
            pass_fractions[pass_iso] = frac
            if first_flood is None and frac >= args.threshold:
                first_flood = pass_iso
        if first_flood is not None:
            truth_rows.append((code, first_flood, source_tag))
        records.append(
            {
                "commune_code": code,
                "district_code": props.get("district_code"),
                "province_en": props.get("province_en"),
                "total_ha": round(total_ha, 2),
                "first_flood_date": first_flood,
                "max_fraction": max(pass_fractions.values()) if pass_fractions else 0.0,
                "pass_fractions": pass_fractions,
            }
        )

    payload = {
        "year": args.year,
        "window": [start.isoformat(), end.isoformat()],
        "baseline": [f"{args.year}-01-01", f"{args.year}-04-15"],
        "window_days": args.window_days,
        "threshold": args.threshold,
        "scale_m": args.scale,
        "source": source_tag,
        "pass_dates": [p.isoformat() for _, _, _, p in windows],
        "communes_evaluated": len(records),
        "communes_flooded_at_threshold": len(truth_rows),
        "communes": records,
    }

    if args.csv_out:
        out_path = Path(args.csv_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["commune_code", "flood_date", "source"])
            w.writerows(truth_rows)
        print(f"wrote {len(truth_rows)} truth rows -> {out_path}", file=sys.stderr, flush=True)

    if args.json_out == "-":
        print(json.dumps(payload, ensure_ascii=False))
    elif args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote JSON -> {out_path}", file=sys.stderr, flush=True)
    else:
        print(
            json.dumps(
                {k: v for k, v in payload.items() if k != "communes"},
                indent=2,
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
