"""Open-Meteo Flood API (GloFAS v4) client tests."""

from __future__ import annotations

import httpx
import pytest

from mekong_shared.cache import InMemoryStateStore
from mekong_shared.glofas import GloFASClient
from mekong_shared.models import RiskTier
from mekong_shared.stations import StationConfig


def _station(
    sid: str = "014501",
    *,
    with_percentiles: bool = True,
) -> StationConfig:
    return StationConfig(
        id=sid,
        name_en="Stung Treng",
        name_kh="ស្ទឹងត្រែង",
        river="Mekong",
        lat=13.5333,
        lng=105.95,
        glofas_lat=13.525,
        glofas_lng=105.875,
        glofas_p50_m3s=6052.4 if with_percentiles else None,
        glofas_p90_m3s=31000.0 if with_percentiles else None,
        glofas_p95_m3s=36000.0 if with_percentiles else None,
        glofas_p99_m3s=48500.0 if with_percentiles else None,
        alarm_stage_m=10.7,
        flood_stage_m=12.0,
    )


def _glofas_item(past_vals: list[float], forecast_vals: list[float], spread_frac: float = 0.2) -> dict:
    all_vals = past_vals + forecast_vals
    n = len(all_vals)
    return {
        "daily": {
            "time": [f"2026-10-{1 + i:02d}" for i in range(n)],
            "river_discharge": all_vals,
            "river_discharge_mean": all_vals,
            "river_discharge_median": all_vals,
            "river_discharge_min": [round(v * (1 - spread_frac), 2) for v in all_vals],
            "river_discharge_max": [round(v * (1 + spread_frac), 2) for v in all_vals],
            "river_discharge_p25": [round(v * (1 - spread_frac / 2), 2) for v in all_vals],
            "river_discharge_p75": [round(v * (1 + spread_frac / 2), 2) for v in all_vals],
        }
    }


async def test_glofas_batches_stations_uses_snapped_coords_and_caches():
    calls = {"count": 0}
    captured_params: list[dict] = []

    st1 = _station("014501")
    st2 = StationConfig(
        id="014901",
        name_en="Kratie",
        river="Mekong",
        lat=12.481,
        lng=106.017,
        glofas_lat=12.425,
        glofas_lng=105.975,
        glofas_p50_m3s=6207.7,
        glofas_p90_m3s=32000.0,
        glofas_p95_m3s=37000.0,
        glofas_p99_m3s=49500.0,
        alarm_stage_m=22.0,
        flood_stage_m=23.0,
    )

    async def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        captured_params.append(dict(request.url.params))
        return httpx.Response(
            200,
            json=[
                _glofas_item(
                    [15000.0] * 7,
                    [20000.0, 28000.0, 32000.0, 37000.0, 49000.0, 45000.0, 38000.0, 34000.0, 30000.0, 25000.0, 22000.0, 20000.0, 19000.0, 18000.0],
                ),
                _glofas_item([15000.0] * 7, [14000.0] * 14),
            ],
        )

    store = InMemoryStateStore()
    client = GloFASClient(
        base_url="https://flood.test/v1",
        state_store=store,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    first = await client.fetch_forecasts_for_stations({"014501": st1, "014901": st2})
    second = await client.fetch_forecasts_for_stations({"014501": st1, "014901": st2})

    assert calls["count"] == 1
    assert captured_params[0]["latitude"] == "13.5250,12.4250"
    assert captured_params[0]["longitude"] == "105.8750,105.9750"
    assert first["014501"].peak_severity is RiskTier.DANGER
    assert first["014501"].forecast_trend == "RISE"
    assert first["014501"].source == "glofas_v4"
    assert first["014501"].sources == ["glofas_v4"]
    assert first["014501"].forecast_days == 14
    assert len(first["014501"].daily_series) == 14
    assert first["014501"].daily_series[2].tier is RiskTier.ADVISORY
    assert first["014501"].daily_series[3].tier is RiskTier.WARNING
    assert first["014501"].daily_series[4].tier is RiskTier.DANGER
    assert first["014501"].ensemble_iqr_ratio == pytest.approx(0.2, abs=0.01)
    assert first["014501"].daily_series[0].confidence_score > first["014501"].daily_series[-1].confidence_score
    assert first["014901"].peak_severity is RiskTier.NORMAL
    assert second["014501"] == first["014501"]


async def test_glofas_surge_ratio_fallback_when_percentiles_absent():
    st = _station("014501", with_percentiles=False)

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_glofas_item(
                [1000.0] * 7,
                [1000.0, 1500.0, 2100.0, 2600.0, 3300.0, 2000.0, 1500.0, 1200.0, 1100.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0],
            ),
        )

    client = GloFASClient(
        base_url="https://flood.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    fc = await client.fetch_station_forecast(st)
    assert fc is not None
    assert fc.daily_series[2].tier is RiskTier.ADVISORY
    assert fc.daily_series[3].tier is RiskTier.WARNING
    assert fc.daily_series[4].tier is RiskTier.DANGER
    assert fc.peak_severity is RiskTier.DANGER


async def test_glofas_http_error_degrades_cleanly():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    client = GloFASClient(
        base_url="https://flood.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    assert await client.fetch_forecasts_for_stations({"014501": _station()}) == {}
    assert await client.fetch_station_forecast(_station()) is None
