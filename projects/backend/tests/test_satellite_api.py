"""Backend API tests for GET /api/v1/communes/{commune_code}/satellite."""

from __future__ import annotations

from mekong_shared.cache import InMemoryStateStore
from mekong_shared.earth_engine import EarthEngineService, SatelliteLayer, SatelliteStats
from mekong_backend.app import create_app

from support import healthy_handlers, running_client, weather_payload

COMMUNE = "080404"  # Kaoh Thum Ka


async def test_satellite_endpoint_returns_ready_layers_and_stats(repo, make_pipeline, settings):
    def fake_compute(code, geojson, center):
        return {
            "stats": SatelliteStats(
                total_area_km2=20.0,
                flooded_area_km2=2.5,
                flooded_area_pct=12.5,
                permanent_water_km2=1.0,
                permanent_water_pct=5.0,
                total_water_pct=17.5,
                sar_scene_date="2026-11-27",
                sar_scene_count=1,
            ),
            "layers": [
                SatelliteLayer(
                    id="flood_extent",
                    tile_url="https://earthengine.googleapis.com/v1/projects/p/maps/abc/tiles/{z}/{x}/{y}",
                    acquisition_date="2026-11-27",
                    source="Sentinel-1 SAR (COPERNICUS/S1_GRD)",
                    available=True,
                ),
            ],
        }

    store = InMemoryStateStore()
    ee_service = EarthEngineService(settings=settings, state_store=store, compute_fn=fake_compute)
    pipeline = make_pipeline(repo, healthy_handlers(), weather_payload(0.0))
    app = create_app(
        settings=settings,
        repo=repo,
        pipeline=pipeline,
        state_store=store,
        earth_engine=ee_service,
    )

    async with running_client(app) as client:
        resp = await client.get(f"/api/v1/communes/{COMMUNE}/satellite")
        assert resp.status_code == 200
        body = resp.json()
        assert body["commune_code"] == COMMUNE
        assert body["gee_status"] == "ready"
        assert body["has_boundary"] is True
        assert body["boundary_geojson"]["type"] in ("Polygon", "MultiPolygon")
        assert body["stats"]["flooded_area_pct"] == 12.5
        assert body["layers"][0]["id"] == "flood_extent"
        assert "{z}/{x}/{y}" in body["layers"][0]["tile_url"]


async def test_satellite_endpoint_unconfigured_still_returns_boundary(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("GCP_PROJECT", raising=False)

    resp = await client.get(f"/api/v1/communes/{COMMUNE}/satellite")
    assert resp.status_code == 200
    body = resp.json()
    assert body["commune_code"] == COMMUNE
    assert body["gee_status"] == "unconfigured"
    assert body["has_boundary"] is True
    assert body["boundary_geojson"] is not None
    assert body["bbox"] is not None


async def test_satellite_endpoint_unknown_commune_returns_404_problem(client):
    resp = await client.get("/api/v1/communes/999999/satellite")
    assert resp.status_code == 404
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["type"].endswith("/not-found")
