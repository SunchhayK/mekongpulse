"""Open-Meteo Flood API (GloFAS v4) client for 14-day hydrological forecasts.

Zero-key primary hydrological forecast source using snapped 0.05-degree mainstem
coordinates from `data/stations.json` and 42-year empirical discharge
percentiles (p50/p90/p95/p99) for severity classification.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timezone
from statistics import median as _median
from typing import Any

import httpx

from .cache import StateStore
from .logging_utils import log_event
from .models import DailyForecastPoint, FloodForecast, RiskTier
from .stations import StationConfig

log = logging.getLogger("mekongpulse.glofas")

_DAILY_VARS = (
    "river_discharge,"
    "river_discharge_mean,"
    "river_discharge_median,"
    "river_discharge_min,"
    "river_discharge_max,"
    "river_discharge_p25,"
    "river_discharge_p75"
)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _safe_float(seq: list[Any] | None, idx: int) -> float | None:
    if not seq or idx >= len(seq):
        return None
    val = seq[idx]
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _classify_discharge(
    discharge: float | None,
    cfg: StationConfig,
    baseline_m3s: float | None,
) -> RiskTier:
    if discharge is None:
        return RiskTier.NORMAL
    if (
        cfg.glofas_p99_m3s is not None
        and cfg.glofas_p95_m3s is not None
        and cfg.glofas_p90_m3s is not None
    ):
        if discharge >= cfg.glofas_p99_m3s:
            return RiskTier.DANGER
        if discharge >= cfg.glofas_p95_m3s:
            return RiskTier.WARNING
        if discharge >= cfg.glofas_p90_m3s:
            return RiskTier.ADVISORY
        return RiskTier.NORMAL

    ref = baseline_m3s if baseline_m3s and baseline_m3s > 0 else 1.0
    ratio = discharge / ref
    if ratio >= 3.2:
        return RiskTier.DANGER
    if ratio >= 2.5:
        return RiskTier.WARNING
    if ratio >= 2.0:
        return RiskTier.ADVISORY
    return RiskTier.NORMAL


def _compute_trend(series: list[float], baseline_m3s: float | None) -> str:
    if not series:
        return "NO_CHANGE"
    start = baseline_m3s if (baseline_m3s is not None and baseline_m3s > 0) else series[0]
    if start <= 0:
        return "NO_CHANGE"
    peak = max(series)
    end = series[-1]
    if peak >= start * 1.10 and end >= start * 1.05:
        return "RISE"
    if end <= start * 0.90:
        return "FALL"
    if peak >= start * 1.15:
        return "RISE"
    return "NO_CHANGE"


class GloFASClient:
    """Async client for Open-Meteo Flood API (GloFAS v4) with StateStore caching."""

    def __init__(
        self,
        base_url: str = "https://flood-api.open-meteo.com/v1",
        *,
        api_key: str | None = None,
        state_store: StateStore | None = None,
        cache_ttl_seconds: int = 3600,
        timeout: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._state_store = state_store
        self._cache_ttl_seconds = cache_ttl_seconds
        self._timeout = timeout
        self._client = http_client

    async def _get(self, params: dict[str, Any]) -> Any:
        url = f"{self._base_url}/flood"
        if self._api_key:
            params = {**params, "apikey": self._api_key}
        if self._client is not None:
            resp = await self._client.get(url, params=params)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()

    async def fetch_station_forecast(
        self,
        cfg: StationConfig,
        *,
        forecast_days: int = 14,
        past_days: int = 7,
    ) -> FloodForecast | None:
        """Fetch multi-day GloFAS forecast for a single station."""
        results = await self.fetch_forecasts_for_stations(
            {cfg.id: cfg},
            forecast_days=forecast_days,
            past_days=past_days,
        )
        return results.get(cfg.id)

    async def fetch_forecasts_for_stations(
        self,
        stations: dict[str, StationConfig],
        *,
        forecast_days: int = 14,
        past_days: int = 7,
    ) -> dict[str, FloodForecast]:
        """Batch-fetch GloFAS forecasts for all stations in a single HTTP request."""
        if not stations:
            return {}

        out: dict[str, FloodForecast] = {}
        missing: list[tuple[str, StationConfig]] = []

        for station_id, cfg in stations.items():
            cache_key = f"glofas:station:{station_id}:{forecast_days}"
            if self._state_store is not None:
                cached = await self._state_store.get_json(cache_key)
                if isinstance(cached, dict):
                    try:
                        out[station_id] = FloodForecast.model_validate(cached)
                        continue
                    except Exception:  # noqa: BLE001
                        pass
            missing.append((station_id, cfg))

        if not missing:
            return out

        lats = ",".join(
            f"{(cfg.glofas_lat if cfg.glofas_lat is not None else cfg.lat):.4f}"
            for _, cfg in missing
        )
        lngs = ",".join(
            f"{(cfg.glofas_lng if cfg.glofas_lng is not None else cfg.lng):.4f}"
            for _, cfg in missing
        )

        try:
            payload = await self._get(
                {
                    "latitude": lats,
                    "longitude": lngs,
                    "daily": _DAILY_VARS,
                    "past_days": past_days,
                    "forecast_days": forecast_days,
                }
            )
        except (httpx.HTTPError, ValueError) as exc:
            log_event(log, "GLOFAS_FETCH_FAILED", station_count=len(missing), error=str(exc))
            return out

        items = payload if isinstance(payload, list) else [payload]
        for (station_id, cfg), item in zip(missing, items):
            if not isinstance(item, dict):
                continue
            forecast = self._parse_station(cfg, item, past_days=past_days)
            if forecast is None:
                continue
            out[station_id] = forecast
            if self._state_store is not None:
                cache_key = f"glofas:station:{station_id}:{forecast_days}"
                await self._state_store.set_json(
                    cache_key,
                    forecast.model_dump(mode="json"),
                    ttl_seconds=self._cache_ttl_seconds,
                )
        return out

    @staticmethod
    def _parse_station(
        cfg: StationConfig,
        payload: dict[str, Any],
        *,
        past_days: int = 7,
    ) -> FloodForecast | None:
        daily = payload.get("daily")
        if not isinstance(daily, dict):
            return None
        times = daily.get("time") or []
        if not times:
            return None

        q_raw = daily.get("river_discharge") or []
        q_mean = daily.get("river_discharge_mean") or []
        q_med = daily.get("river_discharge_median") or []
        q_p25 = daily.get("river_discharge_p25") or []
        q_p75 = daily.get("river_discharge_p75") or []

        # Separate trailing past window from forecast window
        start_idx = past_days if (past_days > 0 and len(times) > past_days) else 0
        past_vals: list[float] = []
        for idx in range(0, start_idx):
            val = _safe_float(q_med, idx)
            if val is None:
                val = _safe_float(q_raw, idx)
            if val is not None:
                past_vals.append(val)
        trailing_median = _median(past_vals) if past_vals else cfg.glofas_p50_m3s

        daily_series: list[DailyForecastPoint] = []
        iqr_ratios: list[float] = []
        forecast_medians: list[float] = []

        for offset, idx in enumerate(range(start_idx, len(times)), start=1):
            try:
                fdate = date.fromisoformat(str(times[idx])[:10])
            except ValueError:
                continue

            med = _safe_float(q_med, idx)
            if med is None:
                med = _safe_float(q_mean, idx)
            if med is None:
                med = _safe_float(q_raw, idx)
            p25 = _safe_float(q_p25, idx)
            p75 = _safe_float(q_p75, idx)

            if med is not None:
                forecast_medians.append(med)

            tier = _classify_discharge(med, cfg, trailing_median)

            if p25 is not None and p75 is not None and med is not None:
                iqr_ratio = max(0.0, (p75 - p25) / max(med, 1.0))
                iqr_ratios.append(iqr_ratio)
                base_conf = _clamp(1.0 / (1.0 + 1.5 * iqr_ratio), 0.15, 0.95)
            else:
                base_conf = 0.65

            # Gentle horizon decay for per-day confidence display
            day_conf = _clamp(base_conf * (1.0 - 0.02 * (offset - 1)), 0.15, 0.95)

            daily_series.append(
                DailyForecastPoint(
                    forecast_date=fdate,
                    lead_day=offset,
                    tier=tier,
                    discharge_median_m3s=round(med, 2) if med is not None else None,
                    discharge_p25_m3s=round(p25, 2) if p25 is not None else None,
                    discharge_p75_m3s=round(p75, 2) if p75 is not None else None,
                    confidence_score=int(round(day_conf * 100)),
                )
            )

        if not daily_series:
            return None

        # Pick peak point: highest severity first, then highest discharge
        peak_point = max(
            daily_series,
            key=lambda p: (p.tier.severity, p.discharge_median_m3s or 0.0),
        )
        peak_time = datetime.combine(peak_point.forecast_date, time(12, 0), tzinfo=timezone.utc)

        # Compute summary IQR ratio over the primary 7-day window (or available days)
        window_iqrs = iqr_ratios[:7] if iqr_ratios else []
        ensemble_iqr_ratio = (
            round(sum(window_iqrs) / len(window_iqrs), 4) if window_iqrs else None
        )
        if ensemble_iqr_ratio is not None:
            confidence = round(_clamp(1.0 / (1.0 + 1.5 * ensemble_iqr_ratio), 0.15, 0.95), 3)
        else:
            confidence = 0.65

        trend = _compute_trend(forecast_medians, trailing_median)

        return FloodForecast(
            station_id=cfg.id,
            issued_at=datetime.now(timezone.utc),
            forecast_days=len(daily_series),
            peak_severity=peak_point.tier,
            peak_time=peak_time,
            forecast_discharge_m3s=peak_point.discharge_median_m3s,
            confidence=confidence,
            source="glofas_v4",
            forecast_trend=trend,
            ensemble_iqr_ratio=ensemble_iqr_ratio,
            daily_series=daily_series,
            sources=["glofas_v4"],
        )


OpenMeteoFloodClient = GloFASClient
