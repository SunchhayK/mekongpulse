"""Open-Meteo deterministic and ensemble weather clients (FR-02).

Pulls 10-day hourly precipitation, precipitation probability, surface + deep
root-zone soil moisture, and daily precipitation sums from Open-Meteo `/v1/forecast`,
plus optional 10-day probabilistic rainfall quantiles (WeatherNext 3) and
multi-model agreement (ECMWF IFS + WeatherNext 2 / GFS) from Open-Meteo `/v1/ensemble`.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from pydantic import BaseModel, Field

from .cache import StateStore
from .logging_utils import log_event
from .models import DailyWeatherPoint, WeatherSnapshot

log = logging.getLogger("mekongpulse.weather")


class WeatherError(Exception):
    pass


class EnsembleWeatherSummary(BaseModel):
    """Probabilistic 10-day precipitation summary from Open-Meteo Ensemble API."""

    province_code: str
    daily_dates: list[date] = Field(default_factory=list)
    daily_p10_mm: list[float] = Field(default_factory=list)
    daily_p50_mm: list[float] = Field(default_factory=list)
    daily_p90_mm: list[float] = Field(default_factory=list)
    p10_7d_mm: float
    p50_7d_mm: float
    p90_7d_mm: float
    spread_7d_mm: float
    model_agreement: float | None = None
    sources: list[str] = Field(default_factory=list)


def _compute_model_agreement(
    totals_7d: list[float],
    fallback_spread: float | None = None,
    fallback_p50: float | None = None,
) -> float | None:
    if len(totals_7d) >= 2:
        hi = max(totals_7d)
        lo = min(totals_7d)
        mean_val = sum(totals_7d) / len(totals_7d)
        if mean_val < 5.0 and (hi - lo) < 10.0:
            return round(max(0.0, min(1.0, 1.0 - (hi - lo) / 25.0)), 3)
        rel_diff = (hi - lo) / max(mean_val, 10.0)
        return round(max(0.0, min(1.0, 1.0 - rel_diff / 1.5)), 3)
    if fallback_spread is not None and fallback_p50 is not None:
        rel_spread = fallback_spread / max(fallback_p50, 15.0)
        return round(max(0.15, min(0.95, 1.0 - min(1.0, rel_spread / 2.0))), 3)
    return None


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def _aggregate_hourly_by_day(
    times: list[str],
    values: list[Any],
    max_days: int = 10,
) -> tuple[list[date], list[float]]:
    if not values:
        return [], []
    if times and len(times) == len(values):
        buckets: dict[date, float] = {}
        order: list[date] = []
        for ts, v in zip(times, values):
            day = _parse_iso_date(ts)
            if day is None:
                continue
            if day not in buckets:
                if len(order) >= max_days:
                    break
                order.append(day)
                buckets[day] = 0.0
            if v is not None:
                buckets[day] += float(v)
        if order:
            return order, [round(buckets[d], 1) for d in order]

    base_day = datetime.now(timezone.utc).date()
    dates: list[date] = []
    totals: list[float] = []
    for day_idx in range(min(max_days, (len(values) + 23) // 24)):
        chunk = values[day_idx * 24 : (day_idx + 1) * 24]
        dates.append(base_day + timedelta(days=day_idx))
        totals.append(round(sum(float(v or 0.0) for v in chunk), 1))
    return dates, totals


class OpenMeteoClient:
    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        timeout: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout
        self._client = http_client

    async def _get(self, params: dict) -> dict:
        url = f"{self._base}/forecast"
        if self._api_key:
            params = {**params, "apikey": self._api_key}
        try:
            if self._client is not None:
                resp = await self._client.get(url, params=params)
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    resp = await client.get(url, params=params)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPError as exc:
            raise WeatherError(f"Open-Meteo request failed: {exc}") from exc

    async def fetch_forecast(
        self,
        province_code: str,
        lat: float,
        lng: float,
        *,
        forecast_days: int = 10,
    ) -> WeatherSnapshot:
        payload = await self._get(
            {
                "latitude": round(lat, 4),
                "longitude": round(lng, 4),
                "hourly": (
                    "precipitation,precipitation_probability,"
                    "soil_moisture_0_to_7cm,soil_moisture_7_to_28cm,soil_moisture_28_to_100cm"
                ),
                "daily": "precipitation_sum,precipitation_probability_max",
                "forecast_days": forecast_days,
                "timezone": "Asia/Phnom_Penh",
            }
        )
        hourly = payload.get("hourly") or {}
        rain = [float(v or 0.0) for v in hourly.get("precipitation", [])]
        moisture_surface = [float(v) for v in hourly.get("soil_moisture_0_to_7cm", []) if v is not None]
        moisture_mid = [float(v) for v in hourly.get("soil_moisture_7_to_28cm", []) if v is not None]
        moisture_deep = [float(v) for v in hourly.get("soil_moisture_28_to_100cm", []) if v is not None]

        if len(rain) < 48:
            raise WeatherError(f"forecast for province {province_code} too short: {len(rain)}h")

        rain_48h = round(sum(rain[:48]), 1)
        rain_7d = round(sum(rain[:168]), 1)
        rain_10d = round(sum(rain[:240]), 1)
        max_rain_24h = round(max(sum(rain[i : i + 24]) for i in range(0, 48)), 1)
        rain_7d_window = rain[:168]
        if len(rain_7d_window) >= 24:
            max_rain_24h_7d = round(
                max(sum(rain_7d_window[i : i + 24]) for i in range(0, len(rain_7d_window) - 23)),
                1,
            )
        else:
            max_rain_24h_7d = round(sum(rain_7d_window), 1)

        # Open-Meteo soil moisture is volumetric (m3/m3); report percent of saturation.
        soil_pct = min(round((moisture_surface[0] * 100.0) if moisture_surface else 0.0, 1), 100.0)
        deep_samples = [arr[0] for arr in (moisture_mid, moisture_deep) if arr]
        if deep_samples:
            deep_soil_pct = min(round((sum(deep_samples) / len(deep_samples)) * 100.0, 1), 100.0)
        else:
            deep_soil_pct = soil_pct

        daily = payload.get("daily") or {}
        daily_times = daily.get("time") or []
        daily_sums = daily.get("precipitation_sum") or []
        daily_probs = daily.get("precipitation_probability_max") or []

        daily_forecast: list[DailyWeatherPoint] = []
        if daily_times and daily_sums:
            for idx, (day_str, psum) in enumerate(zip(daily_times[:forecast_days], daily_sums[:forecast_days])):
                fdate = _parse_iso_date(day_str)
                if fdate is None:
                    continue
                prob = daily_probs[idx] if idx < len(daily_probs) else None
                daily_forecast.append(
                    DailyWeatherPoint(
                        forecast_date=fdate,
                        precipitation_mm=round(float(psum or 0.0), 1),
                        precipitation_probability_max=round(float(prob), 1) if prob is not None else None,
                    )
                )
        else:
            hourly_times = hourly.get("time") or []
            dates, totals = _aggregate_hourly_by_day(hourly_times, rain, max_days=forecast_days)
            for fdate, total_mm in zip(dates, totals):
                daily_forecast.append(
                    DailyWeatherPoint(
                        forecast_date=fdate,
                        precipitation_mm=total_mm,
                    )
                )

        return WeatherSnapshot(
            province_code=province_code,
            latitude=lat,
            longitude=lng,
            precipitation_48h_mm=rain_48h,
            precipitation_7d_mm=rain_7d,
            max_rain_24h_mm=max_rain_24h,
            soil_moisture_pct=soil_pct,
            fetched_at=datetime.now(timezone.utc),
            forecast_days=max(len(daily_forecast), forecast_days),
            precipitation_10d_mm=rain_10d,
            max_rain_24h_7d_mm=max_rain_24h_7d,
            deep_soil_moisture_pct=deep_soil_pct,
            daily_forecast=daily_forecast,
            ensemble_sources=["open_meteo_forecast"],
        )


class OpenMeteoEnsembleClient:
    """Zero-key client for Open-Meteo Ensemble API (WeatherNext 3 + ECMWF/WN2)."""

    def __init__(
        self,
        base_url: str = "https://ensemble-api.open-meteo.com/v1",
        *,
        api_key: str | None = None,
        state_store: StateStore | None = None,
        cache_ttl_seconds: int = 3600,
        timeout: float = 15.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._api_key = api_key
        self._state_store = state_store
        self._cache_ttl_seconds = cache_ttl_seconds
        self._timeout = timeout
        self._client = http_client

    async def _get(self, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base}/ensemble"
        if self._api_key:
            params = {**params, "apikey": self._api_key}
        if self._client is not None:
            resp = await self._client.get(url, params=params)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()

    async def fetch_ensemble(
        self,
        province_code: str,
        lat: float,
        lng: float,
        *,
        forecast_days: int = 10,
    ) -> EnsembleWeatherSummary | None:
        """Fetch 10-day WeatherNext 3 rainfall quantiles and multi-model agreement."""
        cache_key = f"open_meteo_ensemble:province:{province_code}:{forecast_days}"
        if self._state_store is not None:
            cached = await self._state_store.get_json(cache_key)
            if isinstance(cached, dict):
                try:
                    return EnsembleWeatherSummary.model_validate(cached)
                except Exception:  # noqa: BLE001
                    pass

        try:
            wn3_payload = await self._get(
                {
                    "latitude": round(lat, 4),
                    "longitude": round(lng, 4),
                    "models": "google_weathernext3_ensemble_mean",
                    "hourly": "precipitation_p10,precipitation_p25,precipitation_p50,precipitation_p75,precipitation_p90",
                    "forecast_days": forecast_days,
                    "timezone": "Asia/Phnom_Penh",
                }
            )
        except (httpx.HTTPError, ValueError) as exc:
            log_event(
                log,
                "ENSEMBLE_WEATHER_FETCH_FAILED",
                province_code=province_code,
                error=str(exc),
            )
            return None

        hourly = wn3_payload.get("hourly") or {}
        times = hourly.get("time") or []
        p10_h = hourly.get("precipitation_p10") or []
        p50_h = hourly.get("precipitation_p50") or []
        p90_h = hourly.get("precipitation_p90") or []
        if not p50_h:
            return None

        dates, daily_p50 = _aggregate_hourly_by_day(times, p50_h, max_days=forecast_days)
        _, daily_p10 = (
            _aggregate_hourly_by_day(times, p10_h, max_days=forecast_days)
            if p10_h
            else ([], [0.0] * len(daily_p50))
        )
        _, daily_p90 = (
            _aggregate_hourly_by_day(times, p90_h, max_days=forecast_days)
            if p90_h
            else ([], list(daily_p50))
        )

        p10_7d = round(sum(daily_p10[:7]), 1)
        p50_7d = round(sum(daily_p50[:7]), 1)
        p90_7d = round(sum(daily_p90[:7]), 1)
        spread_7d = round(max(0.0, p90_7d - p10_7d), 1)
        sources = ["google_weathernext3"]

        model_7d_totals: list[float] = [p50_7d]
        try:
            multi_payload = await self._get(
                {
                    "latitude": round(lat, 4),
                    "longitude": round(lng, 4),
                    "models": "ecmwf_ifs025_ensemble_mean,google_weathernext2_ensemble_mean",
                    "daily": "precipitation_sum",
                    "forecast_days": forecast_days,
                    "timezone": "Asia/Phnom_Penh",
                }
            )
            daily_multi = multi_payload.get("daily") or {}
            for key, series in daily_multi.items():
                if not key.startswith("precipitation_sum") or not isinstance(series, list):
                    continue
                # Skip individual member keys if a caller mocked full ensemble members
                if "_member" in key:
                    continue
                vals = [float(v or 0.0) for v in series[:7]]
                if vals:
                    model_7d_totals.append(round(sum(vals), 1))
                    if "ecmwf" in key and "ecmwf_ifs025" not in sources:
                        sources.append("ecmwf_ifs025")
                    elif "weathernext2" in key and "google_weathernext2" not in sources:
                        sources.append("google_weathernext2")
                    elif "gfs" in key or "gefs" in key:
                        if "gfs_seamless" not in sources:
                            sources.append("gfs_seamless")
        except (httpx.HTTPError, ValueError) as exc:
            log_event(
                log,
                "ENSEMBLE_MULTIMODEL_FETCH_FAILED",
                province_code=province_code,
                error=str(exc),
            )

        agreement = _compute_model_agreement(
            model_7d_totals,
            fallback_spread=spread_7d,
            fallback_p50=p50_7d,
        )

        summary = EnsembleWeatherSummary(
            province_code=province_code,
            daily_dates=dates,
            daily_p10_mm=daily_p10,
            daily_p50_mm=daily_p50,
            daily_p90_mm=daily_p90,
            p10_7d_mm=p10_7d,
            p50_7d_mm=p50_7d,
            p90_7d_mm=p90_7d,
            spread_7d_mm=spread_7d,
            model_agreement=agreement,
            sources=sources,
        )
        if self._state_store is not None:
            await self._state_store.set_json(
                cache_key,
                summary.model_dump(mode="json"),
                ttl_seconds=self._cache_ttl_seconds,
            )
        return summary

    async def enrich_with_ensemble(
        self,
        snapshot: WeatherSnapshot,
    ) -> WeatherSnapshot:
        """Fetch ensemble data for snapshot's province and merge it into the snapshot."""
        ensemble = await self.fetch_ensemble(
            snapshot.province_code,
            snapshot.latitude,
            snapshot.longitude,
            forecast_days=snapshot.forecast_days,
        )
        return enrich_weather_snapshot(snapshot, ensemble)


def enrich_weather_snapshot(
    snapshot: WeatherSnapshot,
    ensemble: EnsembleWeatherSummary | None,
) -> WeatherSnapshot:
    """Merge ensemble quantiles into a WeatherSnapshot."""
    if ensemble is None:
        return snapshot

    sources = list(dict.fromkeys(snapshot.ensemble_sources or ["open_meteo_forecast"]))
    daily = [d.model_copy() for d in snapshot.daily_forecast]

    updates: dict[str, Any] = {}
    agreement_totals: list[float] = [snapshot.precipitation_7d_mm]

    updates["ensemble_spread_mm"] = ensemble.spread_7d_mm
    agreement_totals.append(ensemble.p50_7d_mm)
    for src in ensemble.sources:
        if src not in sources:
            sources.append(src)

    by_date = {
        d: (
            ensemble.daily_p10_mm[i] if i < len(ensemble.daily_p10_mm) else None,
            ensemble.daily_p50_mm[i] if i < len(ensemble.daily_p50_mm) else None,
            ensemble.daily_p90_mm[i] if i < len(ensemble.daily_p90_mm) else None,
        )
        for i, d in enumerate(ensemble.daily_dates)
    }
    for idx, day in enumerate(daily):
        triple = by_date.get(day.forecast_date)
        if triple is None and idx < len(ensemble.daily_p50_mm):
            triple = (
                ensemble.daily_p10_mm[idx] if idx < len(ensemble.daily_p10_mm) else None,
                ensemble.daily_p50_mm[idx],
                ensemble.daily_p90_mm[idx] if idx < len(ensemble.daily_p90_mm) else None,
            )
        if triple is not None:
            p10, p50, p90 = triple
            day.ensemble_p10_mm = p10
            day.ensemble_p50_mm = p50
            day.ensemble_p90_mm = p90
            day.model_agreement = ensemble.model_agreement

    if ensemble.model_agreement is not None:
        updates["ensemble_agreement"] = ensemble.model_agreement
    else:
        updates["ensemble_agreement"] = _compute_model_agreement(
            agreement_totals,
            fallback_spread=ensemble.spread_7d_mm,
            fallback_p50=ensemble.p50_7d_mm,
        )

    updates["ensemble_sources"] = sources
    updates["daily_forecast"] = daily
    return snapshot.model_copy(update=updates)
