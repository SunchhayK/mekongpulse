"""Commune endpoints: risk map, resolve, search, assessment."""

from __future__ import annotations

from datetime import date, datetime, timezone

from mekong_shared.models import (
    CommuneRisk,
    DailyForecastPoint,
    FloodReason,
    RiskTier,
    StationSnapshot,
    WeatherSnapshot,
)

COMMUNE = "030502"  # Kampong Cham town, served by station 019802


def _warning_snapshot() -> StationSnapshot:
    return StationSnapshot(
        station_id="019802",
        name="Kompong Cham",
        river="Mekong",
        level_m=15.5,
        alarm_stage_m=15.2,
        flood_stage_m=16.2,
        rate_of_rise_m_per_hr=0.0,
        recorded_at=datetime.now(timezone.utc),
    )


async def _seed_warning_state(repo) -> None:
    await repo.save_observation(_warning_snapshot())
    commune = await repo.get_commune(COMMUNE)
    await repo.save_weather(
        WeatherSnapshot(
            province_code=commune.province_code,
            latitude=commune.lat or 12.0,
            longitude=commune.lng or 105.46,
            precipitation_48h_mm=0.0,
            precipitation_7d_mm=0.0,
            max_rain_24h_mm=0.0,
            soil_moisture_pct=50.0,
            fetched_at=datetime.now(timezone.utc),
        )
    )


async def test_assess_warning_ripening_returns_harvest_plan(client, repo):
    await _seed_warning_state(repo)
    response = await client.post(
        f"/api/v1/communes/{COMMUNE}/assess", json={"crop_stage": "RIPENING"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["risk_tier"] == "WARNING"
    assert body["directive"] == "EMERGENCY_HARVEST_ACCELERATION"
    assert body["directives"][0]["action_code"] == "EMERGENCY_HARVEST_ACCELERATION"
    assert body["estimated"] is False
    assert body["audio"] is None  # no Gemini key configured
    assert "កំពង់ចាម" in body["khmer_bulletin"]
    assert body["english_bulletin"]


async def test_assess_without_stage_gives_no_harvest_directive(client, repo):
    """Missing crop_stage must not silently default to RIPENING (emergency harvest)."""
    await _seed_warning_state(repo)
    response = await client.post(f"/api/v1/communes/{COMMUNE}/assess", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["risk_tier"] == "WARNING"
    codes = [d["action_code"] for d in body["directives"]]
    assert "EMERGENCY_HARVEST_ACCELERATION" not in codes
    assert "STAGE_UNKNOWN_PROTECT_AND_MONITOR" in codes


async def test_assess_force_requires_officer(client):
    response = await client.post(
        f"/api/v1/communes/{COMMUNE}/assess",
        json={"with_audio": True, "force": True},
    )
    assert response.status_code == 403
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["type"].endswith("officer-auth-required")


async def test_assess_unknown_commune_is_404_problem(client):
    response = await client.post("/api/v1/communes/999999/assess", json={})
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["type"].endswith("/not-found")
    assert body["status"] == 404
    assert "999999" in body["detail"]


async def test_assess_stationless_commune_is_409(client, repo):
    from mekong_shared.models import Commune

    orphan = Commune(
        code="999001",
        name_kh="ឃុំសាកល្បង",
        name_en="Orphan Test",
        nearest_station_id=None,
        distance_to_station_km=None,
    )
    await repo.seed_communes([orphan])
    response = await client.post(f"/api/v1/communes/{orphan.code}/assess", json={})
    assert response.status_code == 409
    assert response.json()["type"].endswith("assessment-unavailable")


async def test_assess_invalid_crop_stage_is_422_validation_problem(client):
    response = await client.post(f"/api/v1/communes/{COMMUNE}/assess", json={"crop_stage": "HARVEST"})
    assert response.status_code == 422
    assert response.json()["type"].endswith("validation-error")


async def test_resolve_demo_point_and_outside_basin(client):
    response = await client.get("/api/v1/communes/resolve", params={"lat": 11.266, "lng": 105.033})
    assert response.status_code == 200
    body = response.json()
    assert body["commune_code"] == "081001"
    assert body["method"] == "polygon"
    assert body["nearest_station_id"]

    response = await client.get("/api/v1/communes/resolve", params={"lat": 14.058, "lng": 108.277})
    assert response.status_code == 422
    assert response.json()["type"].endswith("outside-basin")


async def test_search_transliteration_and_commune_detail(client):
    body = (await client.get("/api/v1/communes/search", params={"q": "Koh Thom"})).json()
    codes = {c["commune_code"] for c in body}
    assert {"080404", "080405"} <= codes

    detail = (await client.get("/api/v1/communes/080404")).json()
    assert detail["name_en"] == "Kaoh Thum Ka"
    assert detail["district_en"] == "Kaoh Thum"

    assert (await client.get("/api/v1/communes/999999")).status_code == 404


async def test_risk_map_after_sync_and_province_filter(client):
    await client.post("/api/v1/telemetry/sync")
    full = (await client.get("/api/v1/communes/risk-map")).json()
    assert len(full) > 1000
    assert {"commune_code", "tier", "score", "updated_at"} <= set(full[0])

    kandal = (await client.get("/api/v1/communes/risk-map", params={"province": "Kandal"})).json()
    assert 0 < len(kandal) < len(full)
    assert {row["province"] for row in kandal} == {"Kandal"}


async def test_risk_map_and_assess_serialize_7day_and_confidence_fields(client, repo):
    await _seed_warning_state(repo)
    now = datetime.now(timezone.utc)
    await repo.save_commune_risks(
        [
            CommuneRisk(
                commune_code=COMMUNE,
                commune_name_kh="កំពង់ចាម",
                commune_name_en="Kampong Cham",
                province="Kampong Cham",
                tier=RiskTier.WARNING,
                score=72,
                reason=FloodReason.RIVER_PULSE,
                station_id="019802",
                station_level_m=15.5,
                forecast_tier=RiskTier.DANGER,
                forecast_lead_days=4,
                confidence_score=84,
                confidence_level="high",
                forecast_horizon_days=7,
                forecast_sources=["glofas_v4", "weathernext_3"],
                daily_outlook=[
                    DailyForecastPoint(
                        forecast_date=date(2026, 10, 16),
                        lead_day=1,
                        tier=RiskTier.WARNING,
                        projected_level_m=15.6,
                        confidence_score=84,
                    )
                ],
                updated_at=now,
            )
        ]
    )
    rows = (await client.get("/api/v1/communes/risk-map")).json()
    row = next(r for r in rows if r["commune_code"] == COMMUNE)
    assert row["confidence_score"] == 84
    assert row["confidence_level"] == "high"
    assert row["forecast_horizon_days"] == 7
    assert row["forecast_sources"] == ["glofas_v4", "weathernext_3"]
    assert row["daily_outlook"] == []

    full_rows = (await client.get("/api/v1/communes/risk-map?include_outlook=true")).json()
    full = next(r for r in full_rows if r["commune_code"] == COMMUNE)
    assert len(full["daily_outlook"]) == 1
    assert full["daily_outlook"][0]["projected_level_m"] == 15.6
    assert full["daily_outlook"][0]["lead_day"] == 1

    assess_body = (
        await client.post(f"/api/v1/communes/{COMMUNE}/assess", json={"crop_stage": "RIPENING"})
    ).json()
    assert {
        "forecast_horizon_days",
        "confidence_score",
        "confidence_level",
        "daily_outlook",
    } <= set(assess_body)


async def test_upstream_down_returns_502_problem(repo, make_pipeline, make_app):
    """MRCTelemetryError while fetching a missing observation -> 502."""
    from support import running_client

    app = make_app(repository=repo, pipeline=make_pipeline(repo, {}))  # every station 404s
    async with running_client(app) as client:
        response = await client.post(f"/api/v1/communes/{COMMUNE}/assess", json={})
        assert response.status_code == 502
        assert response.json()["type"].endswith("telemetry-unavailable")


async def test_risk_map_and_assess_serialize_forecast_and_confidence_fields(client, repo):
    await _seed_warning_state(repo)
    now = datetime.now(timezone.utc)
    await repo.save_commune_risks(
        [
            CommuneRisk(
                commune_code=COMMUNE,
                commune_name_kh="កំពង់ចាម",
                commune_name_en="Kampong Cham",
                province="Kampong Cham",
                tier=RiskTier.WARNING,
                score=74,
                reason=FloodReason.RIVER_PULSE,
                station_id="019802",
                station_level_m=15.5,
                forecast_tier=RiskTier.DANGER,
                forecast_lead_days=5,
                confidence_score=84,
                confidence_level="high",
                forecast_horizon_days=7,
                forecast_sources=["glofas_v4", "weathernext_3"],
                daily_outlook=[
                    DailyForecastPoint(
                        forecast_date=date(2026, 10, 17),
                        lead_day=1,
                        tier=RiskTier.WARNING,
                        projected_level_m=15.6,
                        rain_mm=12.0,
                        confidence_score=84,
                    )
                ],
                updated_at=now,
            )
        ]
    )

    rows = (await client.get("/api/v1/communes/risk-map")).json()
    match = next(r for r in rows if r["commune_code"] == COMMUNE)
    assert match["confidence_score"] == 84
    assert match["confidence_level"] == "high"
    assert match["forecast_horizon_days"] == 7
    assert match["forecast_sources"] == ["glofas_v4", "weathernext_3"]
    assert match["daily_outlook"] == []

    full_rows = (await client.get("/api/v1/communes/risk-map?include_outlook=true")).json()
    full = next(r for r in full_rows if r["commune_code"] == COMMUNE)
    assert len(full["daily_outlook"]) == 1
    assert full["daily_outlook"][0]["lead_day"] == 1

    assess = (
        await client.post(f"/api/v1/communes/{COMMUNE}/assess", json={"crop_stage": "RIPENING"})
    ).json()
    assert {
        "forecast_tier",
        "forecast_lead_days",
        "forecast_horizon_days",
        "confidence_score",
        "confidence_level",
        "daily_outlook",
    } <= set(assess)


async def test_assess_rate_limited_on_burst_and_audio_with_retry_after(
    repo, settings, make_pipeline, make_app
):
    from support import running_client

    tight = settings.model_copy(
        update={
            "assess_rate_limit_per_min": 2,
            "assess_audio_rate_limit_per_min": 1,
        }
    )
    app = make_app(repository=repo, pipeline=make_pipeline(repo), settings_override=tight)
    async with running_client(app) as client:
        await _seed_warning_state(repo)
        # First request with_audio=True succeeds; second hits audio rate limit with Retry-After
        r1 = await client.post(
            f"/api/v1/communes/{COMMUNE}/assess",
            json={"crop_stage": "RIPENING", "with_audio": True},
            headers={"X-Forwarded-For": "1.1.1.1, 198.51.100.10"},
        )
        assert r1.status_code == 200

        # Spoofing leftmost X-Forwarded-For must NOT bypass rate limit
        r2 = await client.post(
            f"/api/v1/communes/{COMMUNE}/assess",
            json={"crop_stage": "RIPENING", "with_audio": True},
            headers={"X-Forwarded-For": "2.2.2.2, 198.51.100.10"},
        )
        assert r2.status_code == 429
        assert "retry-after" in {k.lower() for k in r2.headers}
        assert r2.json()["type"].endswith("/rate-limited")

    # Separate IP bursting without audio hits general assess limit
    app2 = make_app(repository=repo, pipeline=make_pipeline(repo), settings_override=tight)
    async with running_client(app2) as client:
        for spoof in ("10.0.0.1", "10.0.0.2"):
            ok = await client.post(
                f"/api/v1/communes/{COMMUNE}/assess",
                json={"crop_stage": "RIPENING", "with_audio": False},
                headers={"X-Forwarded-For": f"{spoof}, 198.51.100.99"},
            )
            assert ok.status_code == 200
        throttled = await client.post(
            f"/api/v1/communes/{COMMUNE}/assess",
            json={"crop_stage": "RIPENING", "with_audio": False},
            headers={"X-Forwarded-For": "10.0.0.3, 198.51.100.99"},
        )
        assert throttled.status_code == 429
        assert "retry-after" in {k.lower() for k in throttled.headers}


async def test_satellite_endpoint_rate_limited_with_retry_after(
    repo, settings, make_pipeline, make_app, monkeypatch
):
    from support import running_client

    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("GCP_PROJECT", raising=False)

    tight = settings.model_copy(update={"satellite_rate_limit_per_min": 2})
    app = make_app(repository=repo, pipeline=make_pipeline(repo), settings_override=tight)
    async with running_client(app) as client:
        assert (
            await client.get(
                "/api/v1/communes/080404/satellite",
                headers={"X-Forwarded-For": "1.2.3.4, 198.51.100.55"},
            )
        ).status_code == 200
        assert (
            await client.get(
                "/api/v1/communes/080404/satellite",
                headers={"X-Forwarded-For": "5.6.7.8, 198.51.100.55"},
            )
        ).status_code == 200
        throttled = await client.get(
            "/api/v1/communes/080404/satellite",
            headers={"X-Forwarded-For": "9.10.11.12, 198.51.100.55"},
        )
        assert throttled.status_code == 429
        assert "retry-after" in {k.lower() for k in throttled.headers}
        assert throttled.json()["type"].endswith("/rate-limited")


async def test_search_rejects_overlong_query(client):
    resp = await client.get("/api/v1/communes/search", params={"q": "a" * 121})
    assert resp.status_code == 422


async def test_app_reuses_single_state_store_with_pipeline(repo, settings):
    from mekong_backend.app import create_app
    from support import running_client

    app = create_app(settings=settings, repo=repo)
    async with running_client(app):
        assert app.state.pipeline.state_store is app.state.state_store
