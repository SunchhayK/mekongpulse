"""FR-02: Open-Meteo deterministic + ensemble forecast aggregation tests."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from mekong_shared.cache import InMemoryStateStore
from mekong_shared.models import DailyWeatherPoint
from mekong_shared.weather import (
    EnsembleWeatherSummary,
    OpenMeteoClient,
    OpenMeteoEnsembleClient,
    WeatherError,
    enrich_weather_snapshot,
)


def weather_transport(payload: dict | int, captured_params: list[dict] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if captured_params is not None:
            captured_params.append(dict(request.url.params))
        if isinstance(payload, int):
            return httpx.Response(payload)
        return httpx.Response(200, json=payload)

    return httpx.MockTransport(handler)


def hourly_payload(rain_mm_per_h: float = 1.0, hours: int = 240) -> dict:
    days = max(1, hours // 24)
    return {
        "hourly": {
            "time": [f"2026-10-{1 + i // 24:02d}T{i % 24:02d}:00" for i in range(hours)],
            "precipitation": [rain_mm_per_h] * hours,
            "precipitation_probability": [40] * hours,
            "soil_moisture_0_to_7cm": [0.35] * hours,
            "soil_moisture_7_to_28cm": [0.40] * hours,
            "soil_moisture_28_to_100cm": [0.50] * hours,
        },
        "daily": {
            "time": [f"2026-10-{1 + d:02d}" for d in range(days)],
            "precipitation_sum": [round(rain_mm_per_h * 24, 1)] * days,
            "precipitation_probability_max": [60] * days,
        },
    }


async def test_forecast_aggregates_rain_windows_and_10d_fields():
    captured: list[dict] = []
    client = OpenMeteoClient(
        "https://meteo.test/v1",
        http_client=httpx.AsyncClient(transport=weather_transport(hourly_payload(), captured)),
    )
    snap = await client.fetch_forecast("08", 11.5, 105.0)
    assert snap.province_code == "08"
    assert snap.precipitation_48h_mm == pytest.approx(48.0)
    assert snap.precipitation_7d_mm == pytest.approx(168.0)
    assert snap.precipitation_10d_mm == pytest.approx(240.0)
    assert snap.max_rain_24h_mm == pytest.approx(24.0)
    assert snap.max_rain_24h_7d_mm == pytest.approx(24.0)
    assert snap.soil_moisture_pct == pytest.approx(35.0)
    assert snap.deep_soil_moisture_pct == pytest.approx(45.0)
    assert snap.forecast_days == 10
    assert snap.ensemble_sources == ["open_meteo_forecast"]
    assert len(snap.daily_forecast) == 10
    assert snap.daily_forecast[0].forecast_date == date(2026, 10, 1)
    assert snap.daily_forecast[0].precipitation_probability_max == pytest.approx(60.0)
    assert captured[0]["forecast_days"] == "10"
    assert "runoff" not in captured[0]["hourly"]


async def test_forecast_captures_day5_peak_in_max_rain_24h_7d():
    rain = [0.0] * 240
    for i in range(96, 120):
        rain[i] = 4.0
    payload = {
        "hourly": {
            "precipitation": rain,
            "soil_moisture_0_to_7cm": [0.30] * 240,
        }
    }
    client = OpenMeteoClient(
        "https://meteo.test/v1",
        http_client=httpx.AsyncClient(transport=weather_transport(payload)),
    )
    snap = await client.fetch_forecast("08", 11.5, 105.0)
    assert snap.max_rain_24h_mm == pytest.approx(0.0)
    assert snap.max_rain_24h_7d_mm == pytest.approx(96.0)
    assert snap.deep_soil_moisture_pct == pytest.approx(30.0)
    assert len(snap.daily_forecast) == 10


async def test_forecast_too_short_is_rejected():
    client = OpenMeteoClient(
        "https://meteo.test/v1",
        http_client=httpx.AsyncClient(transport=weather_transport(hourly_payload(hours=47))),
    )
    with pytest.raises(WeatherError):
        await client.fetch_forecast("08", 11.5, 105.0)


async def test_forecast_http_error_raises_weather_error():
    client = OpenMeteoClient(
        "https://meteo.test/v1",
        http_client=httpx.AsyncClient(transport=weather_transport(500)),
    )
    with pytest.raises(WeatherError):
        await client.fetch_forecast("08", 11.5, 105.0)


async def test_ensemble_client_parses_wn3_and_multimodel_with_cache():
    calls = {"count": 0}
    hours = 240
    times = [f"2026-10-{1 + i // 24:02d}T{i % 24:02d}:00" for i in range(hours)]

    async def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        models = request.url.params.get("models", "")
        if "google_weathernext3" in models:
            return httpx.Response(
                200,
                json={
                    "hourly": {
                        "time": times,
                        "precipitation_p10": [0.25] * hours,
                        "precipitation_p50": [0.5] * hours,
                        "precipitation_p90": [1.0] * hours,
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "daily": {
                    "time": [f"2026-10-{1 + d:02d}" for d in range(10)],
                    "precipitation_sum_ecmwf_ifs025_ensemble_mean": [12.0] * 10,
                    "precipitation_sum_google_weathernext2_ensemble_mean": [13.0] * 10,
                }
            },
        )

    store = InMemoryStateStore()
    client = OpenMeteoEnsembleClient(
        "https://ensemble.test/v1",
        state_store=store,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    first = await client.fetch_ensemble("08", 11.5, 105.0)
    second = await client.fetch_ensemble("08", 11.5, 105.0)

    assert first is not None
    assert first.p10_7d_mm == pytest.approx(42.0)
    assert first.p50_7d_mm == pytest.approx(84.0)
    assert first.p90_7d_mm == pytest.approx(168.0)
    assert first.spread_7d_mm == pytest.approx(126.0)
    assert first.model_agreement is not None and first.model_agreement > 0.9
    assert set(first.sources) == {"google_weathernext3", "ecmwf_ifs025", "google_weathernext2"}
    assert second == first
    assert calls["count"] == 2


async def test_ensemble_client_degrades_cleanly_on_error():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    client = OpenMeteoEnsembleClient(
        "https://ensemble.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    assert await client.fetch_ensemble("08", 11.5, 105.0) is None


async def test_enrich_weather_snapshot_merges_ensemble():
    client = OpenMeteoClient(
        "https://meteo.test/v1",
        http_client=httpx.AsyncClient(transport=weather_transport(hourly_payload(rain_mm_per_h=0.5))),
    )
    snap = await client.fetch_forecast("08", 11.5, 105.0)
    assert enrich_weather_snapshot(snap, None) == snap

    ens = EnsembleWeatherSummary(
        province_code="08",
        daily_dates=[date(2026, 10, 1 + d) for d in range(10)],
        daily_p10_mm=[6.0] * 10,
        daily_p50_mm=[12.0] * 10,
        daily_p90_mm=[20.0] * 10,
        p10_7d_mm=42.0,
        p50_7d_mm=84.0,
        p90_7d_mm=140.0,
        spread_7d_mm=98.0,
        model_agreement=0.88,
        sources=["google_weathernext3"],
    )
    merged = enrich_weather_snapshot(snap, ens)
    assert merged.ensemble_spread_mm == pytest.approx(98.0)
    assert merged.ensemble_agreement == pytest.approx(0.88)
    assert merged.ensemble_sources == ["open_meteo_forecast", "google_weathernext3"]
    assert merged.daily_forecast[0].ensemble_p10_mm == pytest.approx(6.0)
    assert merged.daily_forecast[0].ensemble_p50_mm == pytest.approx(12.0)
    assert merged.daily_forecast[0].ensemble_p90_mm == pytest.approx(20.0)
