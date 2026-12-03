"""Tests for Gazetteer boundary helpers and EarthEngineService."""

from __future__ import annotations

import pytest

from mekong_shared.cache import InMemoryStateStore
from mekong_shared.config import DATA_DIR_DEFAULT, Settings
from mekong_shared.earth_engine import (
    EarthEngineService,
    FloodThumbnails,
    SatelliteLayer,
    SatelliteStats,
)
from mekong_shared.pipeline import CommuneNotFound
from mekong_shared.spatial import load_gazetteer

POLYGON_COMMUNE = "080404"  # Kaoh Thum Ka (has official polygon)


def _gazetteer():
    return load_gazetteer(str(DATA_DIR_DEFAULT))


def _unconfigured_settings(monkeypatch) -> Settings:
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("GCP_PROJECT", raising=False)
    return Settings(_env_file=None, earth_engine_enabled=True, earth_engine_project=None)


def test_gazetteer_boundary_bbox_and_area_for_polygon_commune():
    gaz = _gazetteer()
    geojson = gaz.boundary_geojson(POLYGON_COMMUNE)
    assert geojson is not None
    assert geojson["type"] in ("Polygon", "MultiPolygon")

    bbox = gaz.bbox(POLYGON_COMMUNE)
    assert bbox is not None and len(bbox) == 4
    min_lng, min_lat, max_lng, max_lat = bbox
    assert min_lng < max_lng
    assert min_lat < max_lat

    area = gaz.area_sq_km(POLYGON_COMMUNE)
    assert area is not None and area > 0


def test_gazetteer_fallback_bbox_for_polygonless_commune(monkeypatch):
    gaz = _gazetteer()
    polygonless = next(c for c in gaz.all_communes() if gaz.boundary_geometry(c.code) is None)
    assert gaz.boundary_geojson(polygonless.code) is None
    assert gaz.area_sq_km(polygonless.code) is None

    # Verify centroid-based fallback bbox when a commune has coordinates but no polygon.
    commune = gaz.get(POLYGON_COMMUNE)
    assert commune is not None and commune.lat is not None and commune.lng is not None
    monkeypatch.delitem(gaz._geometries, POLYGON_COMMUNE)
    assert gaz.boundary_geojson(POLYGON_COMMUNE) is None
    bbox = gaz.bbox(POLYGON_COMMUNE)
    assert bbox is not None and len(bbox) == 4
    assert bbox[0] < commune.lng < bbox[2]
    assert bbox[1] < commune.lat < bbox[3]


async def test_earth_engine_unconfigured_degrades_with_boundary(monkeypatch):
    gaz = _gazetteer()
    service = EarthEngineService(settings=_unconfigured_settings(monkeypatch))
    state = await service.get_commune_satellite(gaz, POLYGON_COMMUNE)

    assert state.commune_code == POLYGON_COMMUNE
    assert state.has_boundary is True
    assert state.boundary_geojson is not None
    assert state.bbox is not None
    assert state.area_sq_km is not None
    assert state.gee_status == "unconfigured"
    assert state.stats is None
    assert len(state.layers) == 3
    assert all(not layer.available for layer in state.layers)


async def test_earth_engine_ready_and_caches_in_state_store(monkeypatch):
    gaz = _gazetteer()
    store = InMemoryStateStore()
    calls = {"count": 0}

    def fake_compute(code, geojson, center):
        calls["count"] += 1
        assert code == POLYGON_COMMUNE
        assert geojson is not None
        assert center is not None
        return {
            "stats": SatelliteStats(
                total_area_km2=24.5,
                flooded_area_km2=3.4,
                flooded_area_pct=13.9,
                permanent_water_km2=1.8,
                permanent_water_pct=7.3,
                total_water_pct=21.2,
                sar_scene_date="2026-11-26",
                sar_scene_count=2,
                optical_scene_date="2026-11-24",
                optical_cloud_pct=12.4,
                dynamic_world_date="2026-11-24",
            ),
            "layers": [
                SatelliteLayer(
                    id="flood_extent",
                    tile_url="https://earthengine.googleapis.com/v1/projects/p/maps/m1/tiles/{z}/{x}/{y}",
                    acquisition_date="2026-11-26",
                    source="Sentinel-1 SAR (COPERNICUS/S1_GRD)",
                    available=True,
                ),
                SatelliteLayer(
                    id="dynamic_world",
                    tile_url="https://earthengine.googleapis.com/v1/projects/p/maps/m2/tiles/{z}/{x}/{y}",
                    acquisition_date="2026-11-24",
                    source="Google Dynamic World V1",
                    available=True,
                ),
                SatelliteLayer(
                    id="optical_true_color",
                    tile_url="https://earthengine.googleapis.com/v1/projects/p/maps/m3/tiles/{z}/{x}/{y}",
                    acquisition_date="2026-11-24",
                    source="Sentinel-2 (COPERNICUS/S2_SR_HARMONIZED)",
                    available=True,
                ),
            ],
        }

    service = EarthEngineService(
        settings=_unconfigured_settings(monkeypatch),
        state_store=store,
        compute_fn=fake_compute,
    )

    first = await service.get_commune_satellite(gaz, POLYGON_COMMUNE)
    assert first.gee_status == "ready"
    assert first.cached is False
    assert first.stats is not None
    assert first.stats.flooded_area_pct == 13.9
    assert first.layers[0].available is True
    assert calls["count"] == 1

    second = await service.get_commune_satellite(gaz, POLYGON_COMMUNE)
    assert second.gee_status == "ready"
    assert second.cached is True
    assert second.stats is not None
    assert second.stats.flooded_area_pct == 13.9
    assert calls["count"] == 1


async def test_earth_engine_runtime_error_degrades_without_caching(monkeypatch):
    gaz = _gazetteer()
    store = InMemoryStateStore()
    calls = {"count": 0}

    def failing_compute(code, geojson, center):
        calls["count"] += 1
        raise RuntimeError("Earth Engine backend 503")

    service = EarthEngineService(
        settings=_unconfigured_settings(monkeypatch),
        state_store=store,
        compute_fn=failing_compute,
    )

    first = await service.get_commune_satellite(gaz, POLYGON_COMMUNE)
    assert first.gee_status == "unavailable"
    assert first.boundary_geojson is not None
    assert "RuntimeError" in (first.gee_message or "")
    assert calls["count"] == 1

    # Failures must not be cached so subsequent attempts can recover
    second = await service.get_commune_satellite(gaz, POLYGON_COMMUNE)
    assert second.gee_status == "unavailable"
    assert calls["count"] == 2


async def test_earth_engine_unknown_commune_raises_not_found(monkeypatch):
    gaz = _gazetteer()
    service = EarthEngineService(settings=_unconfigured_settings(monkeypatch))
    with pytest.raises(CommuneNotFound):
        await service.get_commune_satellite(gaz, "999999")


async def test_flood_thumbnails_use_injected_fetcher(monkeypatch):
    gaz = _gazetteer()
    thumbs = FloodThumbnails(
        baseline_png=b"base",
        recent_png=b"recent",
        baseline_label="2026-01-01 to 2026-04-15 dry-season median",
        recent_date="2026-11-27",
    )
    seen = []

    def fake_thumbnails(code, geojson, center):
        seen.append((code, geojson is not None, center is not None))
        return thumbs

    service = EarthEngineService(
        settings=_unconfigured_settings(monkeypatch), thumbnail_fn=fake_thumbnails
    )
    assert await service.get_flood_thumbnails(gaz, POLYGON_COMMUNE) == thumbs
    assert seen == [(POLYGON_COMMUNE, True, True)]


async def test_flood_thumbnails_degrade_to_none(monkeypatch):
    gaz = _gazetteer()

    def failing(code, geojson, center):
        raise RuntimeError("thumbnail 500")

    failing_service = EarthEngineService(
        settings=_unconfigured_settings(monkeypatch), thumbnail_fn=failing
    )
    assert await failing_service.get_flood_thumbnails(gaz, POLYGON_COMMUNE) is None

    unconfigured = EarthEngineService(settings=_unconfigured_settings(monkeypatch))
    assert await unconfigured.get_flood_thumbnails(gaz, POLYGON_COMMUNE) is None

    with pytest.raises(CommuneNotFound):
        await unconfigured.get_flood_thumbnails(gaz, "999999")


async def test_as_of_replay_passes_date_through_and_caches_separately(monkeypatch):
    from datetime import datetime, timezone

    gaz = _gazetteer()
    store = InMemoryStateStore()
    seen: list = []

    def fake_compute(code, geojson, center, as_of=None):
        seen.append(as_of)
        return {
            "stats": SatelliteStats(sar_scene_date=(as_of or datetime(2026, 12, 1)).date().isoformat()),
            "layers": [SatelliteLayer(id="flood_extent", source="S1", available=True)],
        }

    def fake_thumbnails(code, geojson, center, as_of=None):
        seen.append(("thumbs", as_of))
        return None

    service = EarthEngineService(
        settings=_unconfigured_settings(monkeypatch),
        state_store=store,
        compute_fn=fake_compute,
        thumbnail_fn=fake_thumbnails,
    )
    as_of = datetime(2024, 9, 20, tzinfo=timezone.utc)

    live = await service.get_commune_satellite(gaz, POLYGON_COMMUNE)
    replay = await service.get_commune_satellite(gaz, POLYGON_COMMUNE, as_of=as_of)
    again = await service.get_commune_satellite(gaz, POLYGON_COMMUNE, as_of=as_of)
    await service.get_flood_thumbnails(gaz, POLYGON_COMMUNE, as_of=as_of)

    assert seen == [None, as_of, ("thumbs", as_of)]
    assert live.stats.sar_scene_date == "2026-12-01"
    assert replay.stats.sar_scene_date == "2024-09-20" and replay.cached is False
    assert again.cached is True
    assert await store.get_json(f"gee:commune:{POLYGON_COMMUNE}:2024-09-20")
