#!/usr/bin/env -S uv run --quiet
# /// script
# requires-python = ">=3.12"
# dependencies = ["shapely>=2.0"]
# ///
"""Build frontend/src/lib/cambodia-outline.json from the raw MEF commune polygons.

The union of all 1,633 ADM3 commune polygons is the national landmass outline.
Simplified to 0.005 deg (~500 m) and stripped of islets so the browser ships a
few hundred points instead of millions.

Output is deterministic: no timestamps, fixed key order, rounded coordinates.
Re-running produces a byte-identical file.

Usage:
  uv run scripts/build_map_outline.py
"""

import json
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parent.parent  # projects/
SRC = ROOT / "data" / "raw" / "mef_commune_boundaries.geojson"
OUT = ROOT / "frontend" / "src" / "lib" / "cambodia-outline.json"

SIMPLIFY_TOLERANCE = 0.005
MIN_ISLET_AREA = 0.0005
DECIMALS = 4
SOURCE_LABEL = "MEF/OCHA commune boundaries (ADM3 union, simplified 0.005 deg)"


def polygons_of(geom: Polygon | MultiPolygon) -> list[Polygon]:
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    return []


def main() -> None:
    raw = json.loads(SRC.read_text(encoding="utf-8"))
    geometries = [
        shape(feature["geometry"])
        for feature in raw["features"]
        if feature.get("geometry") is not None
    ]
    merged = unary_union(geometries)
    simplified = merged.simplify(SIMPLIFY_TOLERANCE, preserve_topology=True)

    rings: list[list[list[float]]] = []
    for polygon in polygons_of(simplified):
        if polygon.area < MIN_ISLET_AREA:
            continue
        coords = [
            [round(lng, DECIMALS), round(lat, DECIMALS)]
            for lng, lat in polygon.exterior.coords
        ]
        rings.append(coords)

    payload = {"version": "1.0.0", "source": SOURCE_LABEL, "rings": rings}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    points = sum(len(ring) for ring in rings)
    print(f"rings: {len(rings)}")
    print(f"points: {points}")
    print(f"bytes: {OUT.stat().st_size}")


if __name__ == "__main__":
    main()
