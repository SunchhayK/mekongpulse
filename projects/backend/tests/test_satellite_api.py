"""Backend API tests for GET /api/v1/communes/{commune_code}/satellite."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from mekong_shared.cache import InMemoryStateStore
from mekong_shared.earth_engine import (
    EarthEngineService,
    FloodThumbnails,
    SatelliteLayer,
    SatelliteStats,
)
from mekong_shared.models import CommuneRisk, RiskTier
from mekong_shared.satellite_inspector import SatelliteInspector
from mekong_shared.tasks import LocalTaskQueue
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


# --- Gemini second opinion (GET /api/v1/communes/{code}/satellite/opinion) ----

MISMATCH_VERDICT = {
    "agreement": "more_water_than_predicted",
    "observed_change_summary_en": "New dark water covers the eastern rice fields.",
    "observed_change_summary_kh": "ទឹកថ្មីគ្របដណ្តប់វាលស្រែខាងកើត។",
    "confidence": "high",
    "caveats": [],
}


class _FakeModels:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls = 0

    def generate_content(self, *, model, contents, config):
        self.calls += 1
        return SimpleNamespace(
            candidates=[
                SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(text=self.reply)]))
            ]
        )


def _opinion_app(repo, make_pipeline, settings, *, reply, task_queue, limit=15):
    gemini_settings = settings.model_copy(
        update={"gemini_api_key": "test-key", "satellite_rate_limit_per_min": limit}
    )
    store = InMemoryStateStore()

    def fake_compute(code, geojson, center):
        return {
            "stats": SatelliteStats(
                flooded_area_km2=4.0,
                flooded_area_pct=16.0,
                sar_scene_date="2026-11-27",
                sar_scene_count=1,
            ),
            "layers": [
                SatelliteLayer(
                    id="flood_extent",
                    tile_url="https://earthengine.test/tiles/{z}/{x}/{y}",
                    source="Sentinel-1 SAR (COPERNICUS/S1_GRD)",
                    available=True,
                )
            ],
        }

    def fake_thumbnails(code, geojson, center):
        return FloodThumbnails(
            baseline_png=b"base", recent_png=b"recent", baseline_label="dry-season median"
        )

    ee_service = EarthEngineService(
        settings=gemini_settings,
        state_store=store,
        compute_fn=fake_compute,
        thumbnail_fn=fake_thumbnails,
    )
    pipeline = make_pipeline(repo, healthy_handlers(), weather_payload(0.0))
    pipeline.settings = gemini_settings
    pipeline.state_store = store
    models = _FakeModels(reply)
    inspector = SatelliteInspector(pipeline, ee_service, client=SimpleNamespace(models=models))
    app = create_app(
        settings=gemini_settings,
        repo=repo,
        pipeline=pipeline,
        state_store=store,
        task_queue=task_queue,
        earth_engine=ee_service,
        satellite_inspector=inspector,
    )
    return app, models


async def _store_normal_risk(repo):
    await repo.save_commune_risks(
        [
            CommuneRisk(
                commune_code=COMMUNE,
                commune_name_kh="កោះធំក",
                commune_name_en="Kaoh Thum Ka",
                tier=RiskTier.NORMAL,
                score=10,
                updated_at=datetime.now(timezone.utc),
            )
        ]
    )


async def test_opinion_endpoint_returns_second_opinion_and_flags_mismatch_once(
    repo, make_pipeline, settings
):
    await _store_normal_risk(repo)
    queue = LocalTaskQueue()
    app, models = _opinion_app(
        repo, make_pipeline, settings, reply=json.dumps(MISMATCH_VERDICT), task_queue=queue
    )

    async with running_client(app) as client:
        first = await client.get(f"/api/v1/communes/{COMMUNE}/satellite/opinion")
        second = await client.get(f"/api/v1/communes/{COMMUNE}/satellite/opinion")

    assert first.status_code == 200
    body = first.json()
    assert body["agreement"] == "more_water_than_predicted"
    assert body["official_risk_tier"] == "NORMAL"
    assert body["observed_change_summary_kh"] == MISMATCH_VERDICT["observed_change_summary_kh"]
    assert second.json()["cached"] is True
    assert models.calls == 1

    # Flagged for officer review exactly once; never published.
    assert len(queue.enqueued) == 1
    payload = queue.enqueued[0].payload
    assert payload["commune_code"] == COMMUNE
    assert payload["trigger"] == "satellite_mismatch"
    assert "2026-11-27" in payload["dedup_key"]
    assert (await repo.get_commune_risk(COMMUNE)).tier is RiskTier.NORMAL


async def test_opinion_endpoint_consistent_result_is_not_flagged(repo, make_pipeline, settings):
    await _store_normal_risk(repo)
    queue = LocalTaskQueue()
    reply = json.dumps({**MISMATCH_VERDICT, "agreement": "consistent"})
    app, _ = _opinion_app(repo, make_pipeline, settings, reply=reply, task_queue=queue)

    async with running_client(app) as client:
        resp = await client.get(f"/api/v1/communes/{COMMUNE}/satellite/opinion")

    assert resp.json()["agreement"] == "consistent"
    assert queue.enqueued == []


async def test_opinion_endpoint_is_rate_limited(repo, make_pipeline, settings):
    await _store_normal_risk(repo)
    app, _ = _opinion_app(
        repo,
        make_pipeline,
        settings,
        reply=json.dumps(MISMATCH_VERDICT),
        task_queue=LocalTaskQueue(),
        limit=1,
    )

    async with running_client(app) as client:
        assert (await client.get(f"/api/v1/communes/{COMMUNE}/satellite/opinion")).status_code == 200
        limited = await client.get(f"/api/v1/communes/{COMMUNE}/satellite/opinion")

    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "60"


async def test_opinion_endpoint_degrades_to_inconclusive_when_unconfigured(client, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("GCP_PROJECT", raising=False)

    resp = await client.get(f"/api/v1/communes/{COMMUNE}/satellite/opinion")

    assert resp.status_code == 200
    assert resp.json()["agreement"] == "inconclusive"


async def test_opinion_endpoint_unknown_commune_returns_404(client):
    resp = await client.get("/api/v1/communes/999999/satellite/opinion")
    assert resp.status_code == 404
