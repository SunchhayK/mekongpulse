"""Google Flood Hub client and multi-source fusion tests."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import httpx

from mekong_shared.cache import InMemoryStateStore
from mekong_shared.flood_hub import FloodHubClient, fuse_flood_forecasts
from mekong_shared.models import DailyForecastPoint, FloodForecast, RiskTier
from mekong_shared.stations import StationConfig


async def test_flood_hub_disabled_returns_none_and_empty():
    client = FloodHubClient(api_key=None)
    assert client.enabled is False
    assert await client.fetch_station_forecast("019802", 12.0, 105.46) is None
    station = StationConfig(
        id="019802",
        name_en="Kompong Cham",
        name_kh="កំពង់ចាម",
        river="Mekong",
        lat=12.0,
        lng=105.46,
        alarm_stage_m=15.2,
        flood_stage_m=16.2,
    )
    assert await client.fetch_forecasts_for_stations({"019802": station}) == {}


async def test_flood_hub_parses_and_caches_multiday_forecast():
    calls = {"count": 0}
    issued = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    peak = issued + timedelta(days=4)

    async def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        assert request.url.params.get("key") == "test-fh-key"
        return httpx.Response(
            200,
            json={
                "floodStatuses": [
                    {
                        "severity": "WARNING",
                        "issuedTime": issued.isoformat(),
                        "peakTime": peak.isoformat(),
                        "forecastDischargeM3s": 32500.0,
                        "confidence": 0.85,
                    }
                ]
            },
        )

    store = InMemoryStateStore()
    client = FloodHubClient(
        api_key="test-fh-key",
        base_url="https://floodhub.test/v1",
        state_store=store,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    first = await client.fetch_station_forecast("019802", 12.0, 105.46)
    second = await client.fetch_station_forecast("019802", 12.0, 105.46)

    assert first is not None
    assert first.station_id == "019802"
    assert first.peak_severity is RiskTier.WARNING
    assert first.forecast_days == 4
    assert first.forecast_discharge_m3s == 32500.0
    assert first.confidence == 0.85
    assert first.sources == ["google_flood_hub"]
    assert second == first
    assert calls["count"] == 1


async def test_flood_hub_v1_schema_severe_maps_to_warning_and_fetches_gauge_series():
    issued = datetime(2026, 10, 16, 0, 0, tzinfo=timezone.utc)
    end = issued + timedelta(days=9)

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "searchLatestFloodStatusByArea" in path:
            return httpx.Response(
                200,
                json={
                    "floodStatuses": [
                        {
                            "gaugeId": "hybas_4120001",
                            "severity": "SEVERE",
                            "issuedTime": issued.isoformat(),
                            "forecastTimeRange": {
                                "start": (issued + timedelta(days=3)).isoformat(),
                                "end": end.isoformat(),
                            },
                            "qualityVerified": True,
                            "forecastTrend": "RISE",
                            "forecastChange": {
                                "valueChange": {"lowerBound": 1.2, "upperBound": 2.2}
                            },
                            "inundationMapSet": {
                                "inundationMaps": [{"level": "HIGH"}]
                            },
                        }
                    ]
                },
            )
        if "queryGaugeForecasts" in path:
            return httpx.Response(
                200,
                json={
                    "forecasts": {
                        "hybas_4120001": {
                            "forecasts": [
                                {
                                    "forecastRanges": [
                                        {
                                            "value": 15.6,
                                            "forecastStartTime": "2026-10-17T00:00:00Z",
                                            "forecastEndTime": "2026-10-18T00:00:00Z",
                                        },
                                        {
                                            "value": 16.5,
                                            "forecastStartTime": "2026-10-18T00:00:00Z",
                                            "forecastEndTime": "2026-10-19T00:00:00Z",
                                        },
                                    ]
                                }
                            ]
                        }
                    }
                },
            )
        if "gaugeModels/hybas_4120001" in path:
            return httpx.Response(
                200,
                json={
                    "gaugeValueUnit": "METERS",
                    "thresholds": {
                        "warningLevel": 15.2,
                        "dangerLevel": 16.2,
                        "extremeDangerLevel": 17.5,
                    },
                },
            )
        return httpx.Response(404)

    store = InMemoryStateStore()
    client = FloodHubClient(
        api_key="test-fh-key",
        base_url="https://floodhub.test/v1",
        state_store=store,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    forecast = await client.fetch_station_forecast("019802", 12.0, 105.46)
    assert forecast is not None
    assert forecast.peak_severity is RiskTier.WARNING
    assert forecast.forecast_days == 9
    assert forecast.quality_verified is True
    assert forecast.forecast_trend == "RISE"
    assert forecast.confidence is not None and 0.7 <= forecast.confidence <= 0.95
    assert len(forecast.daily_series) == 2
    assert forecast.daily_series[0].projected_level_m == 15.6
    assert forecast.daily_series[0].tier is RiskTier.WARNING
    assert forecast.daily_series[1].projected_level_m == 16.5
    assert forecast.daily_series[1].tier is RiskTier.DANGER


def test_fuse_flood_forecasts_conservative_peak_and_14d_series():
    now = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    glofas = FloodForecast(
        station_id="019802",
        issued_at=now,
        forecast_days=14,
        peak_severity=RiskTier.ADVISORY,
        peak_time=now + timedelta(days=5),
        forecast_discharge_m3s=34000.0,
        confidence=0.80,
        source="glofas_v4",
        forecast_trend="RISE",
        ensemble_iqr_ratio=0.18,
        daily_series=[
            DailyForecastPoint(
                forecast_date=date(2026, 10, 17) + timedelta(days=i),
                lead_day=i + 1,
                tier=RiskTier.ADVISORY if i == 4 else RiskTier.NORMAL,
                discharge_median_m3s=32000.0,
                confidence_score=80,
            )
            for i in range(14)
        ],
        sources=["glofas_v4"],
    )
    fh = FloodForecast(
        station_id="019802",
        issued_at=now,
        forecast_days=7,
        peak_severity=RiskTier.WARNING,
        peak_time=now + timedelta(days=3),
        confidence=0.86,
        source="google_flood_hub",
        quality_verified=True,
        forecast_trend="RISE",
        daily_series=[
            DailyForecastPoint(
                forecast_date=date(2026, 10, 17),
                lead_day=1,
                tier=RiskTier.WARNING,
                projected_level_m=15.8,
                confidence_score=86,
            )
        ],
        sources=["google_flood_hub"],
    )

    fused = fuse_flood_forecasts(glofas, fh)
    assert fused is not None
    assert fused.peak_severity is RiskTier.WARNING
    assert fused.forecast_days == 14
    assert len(fused.daily_series) == 14
    assert fused.daily_series[0].tier is RiskTier.WARNING
    assert fused.daily_series[0].projected_level_m == 15.8
    assert fused.daily_series[0].discharge_median_m3s == 32000.0
    assert fused.sources == ["glofas_v4", "google_flood_hub"]
    assert fused.quality_verified is True
    assert fuse_flood_forecasts(glofas, None) == glofas
    assert fuse_flood_forecasts(None, fh) == fh


async def test_flood_hub_http_error_degrades_gracefully():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "unavailable"})

    client = FloodHubClient(
        api_key="test-fh-key",
        base_url="https://floodhub.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    assert await client.fetch_station_forecast("019802", 12.0, 105.46) is None


def _status(severity: str | None, issued: datetime) -> dict:
    item = {"issuedTime": issued.isoformat(), "peakTime": (issued + timedelta(days=3)).isoformat()}
    if severity is not None:
        item["severity"] = severity
    return item


def test_unknown_severity_is_no_signal_not_normal():
    """UNKNOWN / missing severity must not read as a NORMAL ("safe") forecast."""
    issued = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    for payload in (
        {"floodStatuses": [_status("UNKNOWN", issued)]},
        {"floodStatuses": [_status(None, issued)]},
        {"floodStatuses": [_status("SEVERITY_UNSPECIFIED", issued)]},
    ):
        assert FloodHubClient._parse_forecast("019802", payload) is None

    mixed = {"floodStatuses": [_status("UNKNOWN", issued), _status("ABOVE_NORMAL", issued)]}
    forecast = FloodHubClient._parse_forecast("019802", mixed)
    assert forecast is not None
    assert forecast.peak_severity is RiskTier.ADVISORY


def test_unknown_flood_hub_is_skipped_in_fusion_and_never_downgrades():
    issued = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
    glofas = FloodForecast(
        station_id="019802",
        issued_at=issued,
        forecast_days=7,
        peak_severity=RiskTier.WARNING,
        confidence=0.8,
        source="glofas_v4",
        sources=["glofas_v4"],
    )
    unknown = FloodHubClient._parse_forecast(
        "019802", {"floodStatuses": [_status("UNKNOWN", issued)]}
    )
    fused = fuse_flood_forecasts(glofas, unknown)
    assert fused == glofas  # no Flood Hub signal: GloFAS stands alone, confidence untouched
    assert fused.peak_severity is RiskTier.WARNING
