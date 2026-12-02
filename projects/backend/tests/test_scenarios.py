"""What-if scenario simulation and harvest-window triage API."""

from __future__ import annotations

import csv
import io

import pytest
from support import healthy_handlers, running_client, weather_payload


@pytest.fixture
async def scenario_client(repo, settings, make_pipeline, make_app):
    pipeline = make_pipeline(repo, healthy_handlers(), weather_payload(0.0))
    await pipeline.sync()
    app = make_app(repository=repo, pipeline=pipeline)
    async with running_client(app) as client:
        yield client


async def test_baseline_scenario(scenario_client):
    resp = await scenario_client.post("/api/v1/scenarios/simulate", json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["description"] == "Baseline (no overrides)"
    assert body["communes_evaluated"] > 1000
    assert body["escalated_count"] == 0
    assert body["baseline_counts"] == body["scenario_counts"]
    assert "[Rule: SpatialRiskClassifier]" in body["provenance_tags"]


async def test_gauge_rise_escalates_communes(scenario_client):
    resp = await scenario_client.post(
        "/api/v1/scenarios/simulate",
        json={"station_deltas_m": {"Kratie": 8.0}, "crop_stage": "FLOWERING"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["applied_station_deltas_m"] == {"014901": 8.0}
    assert body["escalated_count"] > 0
    top = body["top_escalations"][0]
    assert "[Gauge 014901 Kratie]" in top["provenance"]
    assert body["scenario_counts"]["DANGER"] > body["baseline_counts"]["DANGER"]
    assert all(item["crop_stage"] == "FLOWERING" for item in body["harvest_triage"])


async def test_rain_override_by_province(scenario_client):
    resp = await scenario_client.post(
        "/api/v1/scenarios/simulate", json={"province_rain_deltas_mm": {"Kandal": 150}}
    )
    assert resp.status_code == 200
    assert resp.json()["applied_province_rain_deltas_mm"] == {"Kandal": 150.0}


async def test_unknown_station_is_422(scenario_client):
    resp = await scenario_client.post(
        "/api/v1/scenarios/simulate", json={"station_deltas_m": {"Atlantis": 1.0}}
    )
    assert resp.status_code == 422
    assert "Atlantis" in resp.text


async def test_unknown_province_is_422(scenario_client):
    resp = await scenario_client.post(
        "/api/v1/scenarios/simulate", json={"province_rain_deltas_mm": {"Narnia": 10}}
    )
    assert resp.status_code == 422


async def test_harvest_triage_json(scenario_client):
    resp = await scenario_client.get(
        "/api/v1/triage/harvest", params={"min_tier": "ADVISORY", "limit": 5}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["crop_stage"] == "RIPENING"
    assert body["min_tier"] == "ADVISORY"
    assert body["count"] == len(body["items"]) <= 5
    assert body["count"] > 0
    ranks = [item["rank"] for item in body["items"]]
    assert ranks == list(range(1, len(ranks) + 1))
    assert "[Rule: AgriDecisionEngine]" in body["items"][0]["provenance"]


async def test_harvest_triage_rejects_bad_tier(scenario_client):
    resp = await scenario_client.get("/api/v1/triage/harvest", params={"min_tier": "LOUD"})
    assert resp.status_code == 422


async def test_harvest_triage_csv(scenario_client):
    resp = await scenario_client.get("/api/v1/triage/harvest.csv", params={"limit": 3})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "mekongpulse-harvest-triage.csv" in resp.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(resp.text)))
    assert rows[0][:2] == ["rank", "commune_code"]
    assert 1 < len(rows) <= 4


@pytest.mark.parametrize(
    "payload",
    [
        {"station_deltas_m": {"Kratie": 10.5}},
        {"station_deltas_m": {"Kratie": -5.5}},
        {"province_rain_deltas_mm": {"Kandal": 500.1}},
        {"province_rain_deltas_mm": {"Kandal": -1}},
        {"station_deltas_m": {f"s{i}": 0.1 for i in range(16)}},
        {"province_rain_deltas_mm": {f"p{i}": 1 for i in range(26)}},
    ],
)
async def test_out_of_bounds_overrides_are_422(scenario_client, payload):
    resp = await scenario_client.post("/api/v1/scenarios/simulate", json=payload)
    assert resp.status_code == 422


async def test_bound_edges_are_accepted(scenario_client):
    resp = await scenario_client.post(
        "/api/v1/scenarios/simulate",
        json={"station_deltas_m": {"Kratie": 10.0}, "province_rain_deltas_mm": {"Kandal": 500}},
    )
    assert resp.status_code == 200


async def test_zero_delta_matches_calibrated_sync(repo, make_pipeline, make_app):
    from collections import Counter
    from datetime import datetime, timezone

    from mekong_shared.models import CommuneCalibration

    pipeline = make_pipeline(repo, healthy_handlers(), weather_payload(0.0))
    await pipeline.sync()
    uncalibrated = Counter(r.tier.value for r in await repo.risk_map())
    now = datetime.now(timezone.utc)
    for commune in pipeline.gazetteer.all_communes():
        await repo.save_commune_calibration(
            CommuneCalibration(
                commune_code=commune.code,
                levee_margin_m=50.0,
                lead_time_multiplier=2.0,
                updated_at=now,
            )
        )
    await pipeline.sync()
    calibrated = Counter(r.tier.value for r in await repo.risk_map())
    assert calibrated != uncalibrated  # calibrations actually change tiers

    app = make_app(repository=repo, pipeline=pipeline)
    async with running_client(app) as client:
        body = (await client.post("/api/v1/scenarios/simulate", json={})).json()
    counts = {tier: n for tier, n in body["baseline_counts"].items() if n}
    assert counts == dict(calibrated)
    assert body["scenario_counts"] == body["baseline_counts"]


async def test_simulate_returns_slim_scenario_risks(scenario_client):
    resp = await scenario_client.post(
        "/api/v1/scenarios/simulate", json={"station_deltas_m": {"Kratie": 8.0}}
    )
    assert resp.status_code == 200
    rows = resp.json()["scenario_risks"]
    assert len(rows) > 1000
    for heavy in ("daily_outlook", "drivers", "forecast_sources"):
        assert all(heavy not in row for row in rows)
    assert {"commune_code", "tier", "score", "lat", "lng"} <= set(rows[0])


async def test_large_responses_are_gzip_compressed(scenario_client):
    resp = await scenario_client.post(
        "/api/v1/scenarios/simulate", json={}, headers={"Accept-Encoding": "gzip"}
    )
    assert resp.status_code == 200
    assert resp.headers.get("content-encoding") == "gzip"
    assert resp.json()["communes_evaluated"] > 1000  # httpx transparently decodes

    plain = await scenario_client.post(
        "/api/v1/scenarios/simulate", json={}, headers={"Accept-Encoding": "identity"}
    )
    assert "content-encoding" not in plain.headers
