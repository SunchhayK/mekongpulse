"""Telemetry read APIs + the sync trigger."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from mekong_shared.models import DailyForecastPoint, FloodForecast, RiskTier, StationSnapshot

from support import healthy_handlers, running_client, weather_payload


async def test_latest_empty_until_sync_then_populated(client):
    assert (await client.get("/api/v1/telemetry/latest")).json() == []

    response = await client.post("/api/v1/telemetry/sync")
    assert response.status_code == 200
    body = response.json()
    assert body["stations_polled"] == 11
    assert body["stations_failed"] == []
    assert body["communes_evaluated"] == 1661
    assert sum(body["risk_counts"].values()) == body["communes_evaluated"]
    assert body["worst_tier"] in {"NORMAL", "ADVISORY", "WARNING", "DANGER"}
    assert body["duration_ms"] >= 0

    latest = (await client.get("/api/v1/telemetry/latest")).json()
    by_id = {s["station_id"]: s for s in latest}
    assert set(by_id) == {
        "014501", "014901", "019802", "019806",
        "020102", "020106", "033401", "033402",
        "430102", "550106", "550107",
    }
    assert by_id["019802"]["level_m"] == 12.5
    assert by_id["019802"]["is_stale_fallback"] is False
    assert by_id["019802"]["source"] == "live"
    assert by_id["020102"]["river"] == "Tonlesap"


async def test_sync_degrades_gracefully_with_dead_station(repo, make_pipeline, make_app):
    handlers = {**healthy_handlers(), "019802": 500}
    pipeline = make_pipeline(repo, handlers, weather_payload(0.0))
    app = make_app(repository=repo, pipeline=pipeline)
    async with running_client(app) as client:
        body = (await client.post("/api/v1/telemetry/sync")).json()
        assert body["stations_failed"] == ["019802"]
        assert body["stations_polled"] == 10
        kinds = {w["kind"] for w in body["warnings"] if w["station_id"] == "019802"}
        assert kinds == {"STATION_UNAVAILABLE", "STATION_DROPPED"}
        latest = (await client.get("/api/v1/telemetry/latest")).json()
        assert {s["station_id"] for s in latest} == {
            "014501", "014901", "019806",
            "020102", "020106", "033401", "033402",
            "430102", "550106", "550107",
        }


async def test_hydrograph_returns_series(client, repo):
    await repo.save_observation(
        StationSnapshot(
            station_id="020102",
            name="Prek Kdam",
            river="Tonlesap",
            level_m=6.5,
            alarm_stage_m=9.5,
            flood_stage_m=10.0,
            rate_of_rise_m_per_hr=0.0,
            recorded_at=datetime.now(timezone.utc),
        )
    )
    body = (await client.get("/api/v1/telemetry/hydrograph/020102", params={"hours": 48})).json()
    assert body["station_id"] == "020102"
    assert body["hours"] == 48
    assert len(body["points"]) == 1
    assert body["points"][0]["level_m"] == 6.5
    assert body["points"][0]["t"]
    assert body["forecast"] == []
    assert body["forecast_sources"] == []


async def test_hydrograph_includes_anchored_forecast_and_sources(repo, make_pipeline, make_app):
    now = datetime.now(timezone.utc)
    await repo.save_observation(
        StationSnapshot(
            station_id="020102",
            name="Prek Kdam",
            river="Tonlesap",
            level_m=6.5,
            alarm_stage_m=9.5,
            flood_stage_m=10.5,
            rate_of_rise_m_per_hr=0.01,
            recorded_at=now,
        )
    )
    pipeline = make_pipeline(repo)
    ff = FloodForecast(
        station_id="020102",
        issued_at=now,
        forecast_days=7,
        peak_severity=RiskTier.ADVISORY,
        source="fused",
        sources=["glofas_v4", "google_flood_hub"],
        daily_series=[
            DailyForecastPoint(
                forecast_date=date(2026, 10, 16),
                lead_day=1,
                tier=RiskTier.NORMAL,
                discharge_median_m3s=1000.0,
                discharge_p25_m3s=900.0,
                discharge_p75_m3s=1100.0,
                rain_mm=8.5,
                confidence_score=88,
            ),
            DailyForecastPoint(
                forecast_date=date(2026, 10, 17),
                lead_day=2,
                tier=RiskTier.ADVISORY,
                discharge_median_m3s=1500.0,
                discharge_p25_m3s=1300.0,
                discharge_p75_m3s=1800.0,
                rain_mm=24.0,
                confidence_score=81,
            ),
        ],
    )
    await pipeline.state_store.set_json(
        "flood_forecast:station:020102", ff.model_dump(mode="json")
    )
    app = make_app(repository=repo, pipeline=pipeline)
    async with running_client(app) as client:
        body = (await client.get("/api/v1/telemetry/hydrograph/020102")).json()
        assert body["forecast_sources"] == ["glofas_v4", "google_flood_hub"]
        assert len(body["forecast"]) == 2
        day1, day2 = body["forecast"]
        assert day1["recorded_at"] == "2026-10-16T00:00:00+00:00"
        assert day1["lead_day"] == 1
        assert day1["level_m"] == pytest.approx(6.5)
        assert day1["level_low_m"] < day1["level_m"] < day1["level_high_m"]
        assert day1["discharge_median_m3s"] == pytest.approx(1000.0)
        assert day1["rain_mm"] == pytest.approx(8.5)
        assert day1["tier"] == "NORMAL"
        assert day1["confidence_score"] == 88
        assert day1["source"] == "fused"

        assert day2["recorded_at"] == "2026-10-17T00:00:00+00:00"
        assert day2["level_m"] > day1["level_m"]
        assert day2["level_low_m"] < day2["level_m"] < day2["level_high_m"]
    assert body["forecast"] == []
    assert body["forecast_sources"] == []


async def test_hydrograph_includes_anchored_forecast_and_sources(repo, make_pipeline, make_app):
    pipeline = make_pipeline(repo)
    now = datetime.now(timezone.utc)
    await repo.save_observation(
        StationSnapshot(
            station_id="020102",
            name="Prek Kdam",
            river="Tonlesap",
            level_m=6.5,
            alarm_stage_m=9.5,
            flood_stage_m=10.0,
            rate_of_rise_m_per_hr=0.0,
            recorded_at=now,
        )
    )
    ff = FloodForecast(
        station_id="020102",
        issued_at=now,
        forecast_days=3,
        peak_severity=RiskTier.ADVISORY,
        source="glofas_v4+google_flood_hub",
        sources=["glofas_v4", "google_flood_hub"],
        daily_series=[
            DailyForecastPoint(
                forecast_date=date(2026, 10, 17),
                lead_day=1,
                tier=RiskTier.NORMAL,
                discharge_median_m3s=1000.0,
                discharge_p25_m3s=900.0,
                discharge_p75_m3s=1100.0,
                rain_mm=4.0,
                confidence_score=86,
            ),
            DailyForecastPoint(
                forecast_date=date(2026, 10, 18),
                lead_day=2,
                tier=RiskTier.ADVISORY,
                discharge_median_m3s=1500.0,
                discharge_p25_m3s=1300.0,
                discharge_p75_m3s=1700.0,
                rain_mm=22.5,
                confidence_score=78,
            ),
            DailyForecastPoint(
                forecast_date=date(2026, 10, 19),
                lead_day=3,
                tier=RiskTier.WARNING,
                projected_level_m=8.2,
                projected_level_low_m=7.8,
                projected_level_high_m=8.6,
                discharge_median_m3s=1800.0,
                rain_mm=15.0,
                confidence_score=71,
            ),
        ],
    )
    await pipeline.state_store.set_json(
        "flood_forecast:station:020102", ff.model_dump(mode="json")
    )
    app = make_app(repository=repo, pipeline=pipeline)
    async with running_client(app) as client:
        body = (await client.get("/api/v1/telemetry/hydrograph/020102")).json()

    assert body["forecast_sources"] == ["glofas_v4", "google_flood_hub"]
    assert len(body["forecast"]) == 3

    day1, day2, day3 = body["forecast"]
    assert day1["recorded_at"] == "2026-10-17T00:00:00+00:00"
    assert day1["lead_day"] == 1
    assert day1["level_m"] == pytest.approx(6.5)
    assert day1["level_low_m"] < day1["level_m"] < day1["level_high_m"]
    assert day1["source"] == "glofas_v4+google_flood_hub"
    assert day1["confidence_score"] == 86

    assert day2["level_m"] > day1["level_m"]
    assert day2["level_low_m"] < day2["level_m"] < day2["level_high_m"]
    assert day2["rain_mm"] == pytest.approx(22.5)
    assert day2["tier"] == "ADVISORY"

    assert day3["level_m"] == pytest.approx(8.2)
    assert day3["level_low_m"] == pytest.approx(7.8)
    assert day3["level_high_m"] == pytest.approx(8.6)
    assert day3["tier"] == "WARNING"


async def test_scheduler_endpoints_require_admin_token_when_configured(
    repo, settings, make_pipeline, make_app
):
    locked = settings.model_copy(update={"admin_token": "tok-123"})
    app = make_app(repository=repo, pipeline=make_pipeline(repo), settings_override=locked)
    async with running_client(app) as client:
        response = await client.post("/api/v1/telemetry/sync")
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/problem+json")
        response = await client.post("/api/v1/patrol/run")
        assert response.status_code == 401
        response = await client.post(
            "/api/v1/telemetry/sync", headers={"authorization": "Bearer tok-123"}
        )
        assert response.status_code == 200


async def test_hydrograph_rejects_out_of_bounds_hours(client):
    neg = await client.get("/api/v1/telemetry/hydrograph/020102", params={"hours": -5})
    assert neg.status_code == 422

    zero = await client.get("/api/v1/telemetry/hydrograph/020102", params={"hours": 0})
    assert zero.status_code == 422

    huge = await client.get("/api/v1/telemetry/hydrograph/020102", params={"hours": 999999})
    assert huge.status_code == 422

    low_ok = await client.get("/api/v1/telemetry/hydrograph/020102", params={"hours": 1})
    assert low_ok.status_code == 200

    high_ok = await client.get("/api/v1/telemetry/hydrograph/020102", params={"hours": 720})
    assert high_ok.status_code == 200


async def test_coverage_reports_scored_communes_and_offline_gauges(client, repo):
    # Fixture readings are stamped at a fixed BASE_TIME; widen the freshness window.
    state = client._transport.app.state
    state.settings = state.settings.model_copy(update={"telemetry_stale_after_minutes": 10**7})
    before = (await client.get("/api/v1/telemetry/coverage")).json()
    assert before["stations_total"] == 11
    assert before["stations_online"] == 0
    assert len(before["offline_stations"]) == 11
    assert before["offline_stations"][0]["last_recorded_at"] is None
    assert before["scored_communes"] == 0
    assert before["total_communes"] > 1000
    assert before["withheld_communes"] == sum(
        s["affected_communes"] for s in before["offline_stations"]
    )
    assert all(s["has_reading"] is False for s in before["offline_stations"])

    assert (await client.post("/api/v1/telemetry/sync")).status_code == 200
    after = (await client.get("/api/v1/telemetry/coverage")).json()
    assert after["stations_online"] == 11 and after["offline_stations"] == []
    assert after["scored_communes"] == 1661
    assert after["withheld_communes"] == 0

    stale = await repo.latest_observation("019802")
    await repo.save_observation(stale.model_copy(update={"is_stale_fallback": True, "source": "cache"}))
    degraded = (await client.get("/api/v1/telemetry/coverage")).json()
    assert degraded["stations_online"] == 10
    [offline] = degraded["offline_stations"]
    assert offline["station_id"] == "019802" and offline["source"] == "cache"
    assert offline["has_reading"] is True
    assert offline["affected_communes"] > 0
    # Cached/fallback stations are still scored, so withheld_communes stays 0.
    assert degraded["withheld_communes"] == 0


async def test_coverage_marks_old_live_readings_offline(client):
    assert (await client.post("/api/v1/telemetry/sync")).status_code == 200
    body = (await client.get("/api/v1/telemetry/coverage")).json()
    # BASE_TIME readings are far older than the 120-minute default freshness window.
    assert body["stations_online"] == 0
    assert {s["source"] for s in body["offline_stations"]} == {"live"}
