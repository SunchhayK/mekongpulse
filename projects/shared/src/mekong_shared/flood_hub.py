"""Google Flood Hub API client and multi-source flood forecast fusion (IMP-04).

Layers 3-14 day river flood forecasts alongside live MRC gauge readings and
Open-Meteo GloFAS v4 forecasts. When `flood_hub_api_key` is unset, all client
methods degrade cleanly to None / empty dict so dev and offline runs require
zero external credentials.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from .cache import StateStore
from .logging_utils import log_event
from .models import DailyForecastPoint, FloodForecast, RiskTier
from .stations import StationConfig

log = logging.getLogger("mekongpulse.flood_hub")

_SEVERITY_MAP: dict[str, RiskTier] = {
    "EXTREME": RiskTier.DANGER,
    "DANGER": RiskTier.DANGER,
    "SEVERE": RiskTier.WARNING,
    "WARNING": RiskTier.WARNING,
    "HIGH": RiskTier.WARNING,
    "ABOVE_NORMAL": RiskTier.ADVISORY,
    "ADVISORY": RiskTier.ADVISORY,
    "MODERATE": RiskTier.ADVISORY,
    "NO_FLOODING": RiskTier.NORMAL,
    "NORMAL": RiskTier.NORMAL,
}
# UNKNOWN, missing, or unrecognized severities are "no signal", never NORMAL:
# missing data must not read as safe (INV-03), so such statuses are skipped.

_INUNDATION_LEVEL_DELTA: dict[str, float] = {
    "HIGH": 0.05,
    "MEDIUM": 0.0,
    "LOW": -0.10,
}


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _severity_to_tier(raw: str | None) -> RiskTier | None:
    """Map a Flood Hub severity to a tier; None means no usable signal."""
    if not raw:
        return None
    return _SEVERITY_MAP.get(raw.strip().upper())


def _derive_confidence(item: dict[str, Any]) -> tuple[float | None, bool | None]:
    raw_qv = item.get("qualityVerified")
    if raw_qv is None:
        raw_qv = item.get("quality_verified")
    quality_verified = bool(raw_qv) if raw_qv is not None else None

    explicit = item.get("confidence")
    if explicit is not None:
        try:
            return round(max(0.0, min(1.0, float(explicit))), 3), quality_verified
        except (TypeError, ValueError):
            pass

    has_signal = quality_verified is not None
    base = 0.85 if quality_verified is True else (0.55 if quality_verified is False else 0.70)

    inundation_set = item.get("inundationMapSet") or {}
    inundation_maps = inundation_set.get("inundationMaps") or []
    if isinstance(inundation_maps, list) and inundation_maps:
        deltas = [
            _INUNDATION_LEVEL_DELTA[str(m.get("level")).upper()]
            for m in inundation_maps
            if isinstance(m, dict) and str(m.get("level") or "").upper() in _INUNDATION_LEVEL_DELTA
        ]
        if deltas:
            has_signal = True
            base += sum(deltas) / len(deltas)

    forecast_change = item.get("forecastChange") or {}
    value_change = forecast_change.get("valueChange") or {}
    lower = value_change.get("lowerBound")
    upper = value_change.get("upperBound")
    if lower is not None and upper is not None:
        try:
            width = abs(float(upper) - float(lower))
            has_signal = True
            base -= min(0.25, width * 0.08)
        except (TypeError, ValueError):
            pass

    if not has_signal:
        return None, None
    return round(max(0.15, min(0.95, base)), 3), quality_verified


def _classify_gauge_value(
    value: float,
    thresholds: dict[str, Any] | None,
    fallback_tier: RiskTier,
) -> RiskTier:
    if not isinstance(thresholds, dict) or not thresholds:
        return fallback_tier
    extreme = thresholds.get("extremeDangerLevel")
    danger = thresholds.get("dangerLevel")
    warning = thresholds.get("warningLevel")
    if extreme is not None and value >= float(extreme):
        return RiskTier.DANGER
    if danger is not None and value >= float(danger):
        return RiskTier.DANGER
    if warning is not None and value >= float(warning):
        return RiskTier.WARNING
    return RiskTier.NORMAL


def fuse_flood_forecasts(
    glofas: FloodForecast | None,
    flood_hub: FloodForecast | None,
) -> FloodForecast | None:
    """Fuse GloFAS v4 and Google Flood Hub forecasts conservatively (INV-03).

    - Peak severity takes the conservative maximum (never downgrades an alert).
    - Preserves the full 14-day `daily_series` from GloFAS while overlaying
      Flood Hub daily points (higher tier, water-level projections) where dates match.
    - Combines confidence (boosting slightly when both sources agree on severity,
      damping slightly when they diverge).
    """
    if glofas is None:
        return flood_hub
    if flood_hub is None:
        return glofas

    peak_severity = (
        flood_hub.peak_severity
        if flood_hub.peak_severity.severity >= glofas.peak_severity.severity
        else glofas.peak_severity
    )
    peak_time = (
        flood_hub.peak_time
        if flood_hub.peak_severity.severity > glofas.peak_severity.severity
        and flood_hub.peak_time is not None
        else (glofas.peak_time or flood_hub.peak_time)
    )

    sources = list(
        dict.fromkeys(
            (glofas.sources or [glofas.source]) + (flood_hub.sources or [flood_hub.source])
        )
    )

    # Merge daily_series keyed by forecast_date, preserving GloFAS 14-day envelope
    by_date: dict[date, DailyForecastPoint] = {
        pt.forecast_date: pt.model_copy() for pt in glofas.daily_series
    }
    for fh_pt in flood_hub.daily_series:
        existing = by_date.get(fh_pt.forecast_date)
        if existing is None:
            by_date[fh_pt.forecast_date] = fh_pt.model_copy()
        else:
            merged_tier = (
                fh_pt.tier if fh_pt.tier.severity > existing.tier.severity else existing.tier
            )
            by_date[fh_pt.forecast_date] = existing.model_copy(
                update={
                    "tier": merged_tier,
                    "projected_level_m": fh_pt.projected_level_m
                    if fh_pt.projected_level_m is not None
                    else existing.projected_level_m,
                    "projected_level_low_m": fh_pt.projected_level_low_m
                    if fh_pt.projected_level_low_m is not None
                    else existing.projected_level_low_m,
                    "projected_level_high_m": fh_pt.projected_level_high_m
                    if fh_pt.projected_level_high_m is not None
                    else existing.projected_level_high_m,
                    "discharge_median_m3s": existing.discharge_median_m3s
                    if existing.discharge_median_m3s is not None
                    else fh_pt.discharge_median_m3s,
                    "confidence_score": int(
                        round((existing.confidence_score + fh_pt.confidence_score) / 2.0)
                    ),
                }
            )

    ordered_dates = sorted(by_date.keys())
    daily_series = [
        by_date[d].model_copy(update={"lead_day": idx})
        for idx, d in enumerate(ordered_dates, start=1)
    ]

    # Combine confidence: weighted average with agreement bonus/penalty
    c_vals = [c for c in (glofas.confidence, flood_hub.confidence) if c is not None]
    if len(c_vals) == 2:
        tier_gap = abs(glofas.peak_severity.severity - flood_hub.peak_severity.severity)
        agreement_adj = 0.05 if tier_gap == 0 else (-0.06 * tier_gap)
        combined_conf = round(max(0.15, min(0.98, (c_vals[0] + c_vals[1]) / 2.0 + agreement_adj)), 3)
    elif len(c_vals) == 1:
        combined_conf = c_vals[0]
    else:
        combined_conf = None

    trend = flood_hub.forecast_trend or glofas.forecast_trend
    if glofas.forecast_trend == "RISE" or flood_hub.forecast_trend == "RISE":
        trend = "RISE"

    return FloodForecast(
        station_id=glofas.station_id or flood_hub.station_id,
        commune_code=glofas.commune_code or flood_hub.commune_code,
        issued_at=max(glofas.issued_at, flood_hub.issued_at),
        forecast_days=max(glofas.forecast_days, flood_hub.forecast_days, len(daily_series)),
        peak_severity=peak_severity,
        peak_time=peak_time,
        forecast_discharge_m3s=glofas.forecast_discharge_m3s or flood_hub.forecast_discharge_m3s,
        confidence=combined_conf,
        source="fused",
        quality_verified=flood_hub.quality_verified,
        forecast_trend=trend,
        ensemble_iqr_ratio=glofas.ensemble_iqr_ratio,
        daily_series=daily_series,
        sources=sources,
    )


class FloodHubClient:
    """Thin async client for the Google Flood Hub API with StateStore caching."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str = "https://floodforecasting.googleapis.com/v1",
        state_store: StateStore | None = None,
        cache_ttl_seconds: int = 3600,
        timeout: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._state_store = state_store
        self._cache_ttl_seconds = cache_ttl_seconds
        self._timeout = timeout
        self._client = http_client

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base_url}/{path.lstrip('/')}"
        params = {"key": self._api_key} if self._api_key else None
        if self._client is not None:
            resp = await self._client.post(url, params=params, json=body)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(url, params=params, json=body)
        resp.raise_for_status()
        return resp.json()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._base_url}/{path.lstrip('/')}"
        query = dict(params or {})
        if self._api_key:
            query["key"] = self._api_key
        if self._client is not None:
            resp = await self._client.get(url, params=query)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.get(url, params=query)
        resp.raise_for_status()
        return resp.json()

    async def _fetch_gauge_model(self, gauge_id: str) -> dict[str, Any] | None:
        cache_key = f"flood_hub:gauge_model:{gauge_id}"
        if self._state_store is not None:
            cached = await self._state_store.get_json(cache_key)
            if isinstance(cached, dict):
                return cached
        try:
            model = await self._get(f"gaugeModels/{gauge_id}")
        except (httpx.HTTPError, ValueError) as exc:
            log_event(log, "FLOOD_HUB_GAUGE_MODEL_FAILED", gauge_id=gauge_id, error=str(exc))
            return None
        if isinstance(model, dict) and self._state_store is not None:
            await self._state_store.set_json(cache_key, model, ttl_seconds=86400)
        return model if isinstance(model, dict) else None

    async def fetch_gauge_forecasts(
        self,
        gauge_id: str,
        *,
        fallback_tier: RiskTier = RiskTier.NORMAL,
        confidence: float | None = None,
    ) -> list[DailyForecastPoint]:
        """Fetch quantitative daily forecast points for a specific Flood Hub gaugeId."""
        if not self._api_key:
            return []
        try:
            payload = await self._get("gauges:queryGaugeForecasts", params={"gaugeIds": gauge_id})
        except (httpx.HTTPError, ValueError) as exc:
            log_event(log, "FLOOD_HUB_GAUGE_FORECAST_FAILED", gauge_id=gauge_id, error=str(exc))
            return []

        gauge_model = await self._fetch_gauge_model(gauge_id)
        unit = str((gauge_model or {}).get("gaugeValueUnit") or "").upper()
        thresholds = (gauge_model or {}).get("thresholds") if isinstance(gauge_model, dict) else None

        forecasts_container = payload.get("forecasts") or {}
        if isinstance(forecasts_container, dict):
            gauge_entry = forecasts_container.get(gauge_id) or {}
            forecast_list = gauge_entry.get("forecasts") or []
        elif isinstance(forecasts_container, list):
            forecast_list = forecasts_container
        else:
            forecast_list = []

        if not forecast_list or not isinstance(forecast_list[0], dict):
            return []

        ranges = forecast_list[0].get("forecastRanges") or []
        if not isinstance(ranges, list):
            return []

        by_date: dict[date, float] = {}
        order: list[date] = []
        for entry in ranges:
            if not isinstance(entry, dict):
                continue
            val = entry.get("value")
            ts = entry.get("forecastStartTime") or entry.get("forecastEndTime")
            if val is None or not isinstance(ts, str) or len(ts) < 10:
                continue
            try:
                fdate = date.fromisoformat(ts[:10])
                num = float(val)
            except (TypeError, ValueError):
                continue
            if fdate not in by_date:
                order.append(fdate)
                by_date[fdate] = num
            else:
                by_date[fdate] = max(by_date[fdate], num)

        conf_score = int(round((confidence if confidence is not None else 0.7) * 100))
        points: list[DailyForecastPoint] = []
        for lead_day, fdate in enumerate(order[:14], start=1):
            val = round(by_date[fdate], 2)
            sev = _classify_gauge_value(val, thresholds, fallback_tier)
            points.append(
                DailyForecastPoint(
                    forecast_date=fdate,
                    lead_day=lead_day,
                    tier=sev,
                    projected_level_m=val if unit == "METERS" else None,
                    discharge_median_m3s=val if unit != "METERS" else None,
                    confidence_score=max(0, min(100, conf_score)),
                )
            )
        return points

    async def fetch_station_forecast(
        self,
        station_id: str,
        lat: float,
        lng: float,
        *,
        radius_deg: float = 0.25,
    ) -> FloodForecast | None:
        """Fetch latest multi-day flood forecast near a station's coordinates."""
        if not self._api_key:
            return None

        cache_key = f"flood_hub:station:{station_id}"
        if self._state_store is not None:
            cached = await self._state_store.get_json(cache_key)
            if isinstance(cached, dict):
                try:
                    return FloodForecast.model_validate(cached)
                except Exception:  # noqa: BLE001
                    pass

        body = {
            "loop": {
                "vertices": [
                    {"latitude": lat - radius_deg, "longitude": lng - radius_deg},
                    {"latitude": lat - radius_deg, "longitude": lng + radius_deg},
                    {"latitude": lat + radius_deg, "longitude": lng + radius_deg},
                    {"latitude": lat + radius_deg, "longitude": lng - radius_deg},
                ]
            }
        }
        try:
            payload = await self._post("floodStatus:searchLatestFloodStatusByArea", body)
        except (httpx.HTTPError, ValueError) as exc:
            log_event(log, "FLOOD_HUB_FETCH_FAILED", station_id=station_id, error=str(exc))
            return None

        forecast, gauge_id = self._parse_forecast_with_gauge(station_id, payload)
        if forecast is not None and gauge_id:
            daily_series = await self.fetch_gauge_forecasts(
                gauge_id,
                fallback_tier=forecast.peak_severity,
                confidence=forecast.confidence,
            )
            if daily_series:
                peak_discharge = max(
                    (p.discharge_median_m3s for p in daily_series if p.discharge_median_m3s is not None),
                    default=forecast.forecast_discharge_m3s,
                )
                forecast = forecast.model_copy(
                    update={
                        "daily_series": daily_series,
                        "forecast_days": max(1, min(14, max(forecast.forecast_days, len(daily_series)))),
                        "forecast_discharge_m3s": peak_discharge,
                    }
                )

        if forecast is not None and self._state_store is not None:
            await self._state_store.set_json(
                cache_key,
                forecast.model_dump(mode="json"),
                ttl_seconds=self._cache_ttl_seconds,
            )
        return forecast

    async def fetch_forecasts_for_stations(
        self,
        stations: dict[str, StationConfig],
    ) -> dict[str, FloodForecast]:
        """Fetch forecasts for every station in the roster; returns {} when disabled."""
        if not self._api_key:
            return {}
        out: dict[str, FloodForecast] = {}
        for station_id, cfg in stations.items():
            forecast = await self.fetch_station_forecast(station_id, cfg.lat, cfg.lng)
            if forecast is not None:
                out[station_id] = forecast
        return out

    @classmethod
    def _parse_forecast(cls, station_id: str, payload: dict[str, Any]) -> FloodForecast | None:
        forecast, _ = cls._parse_forecast_with_gauge(station_id, payload)
        return forecast

    @staticmethod
    def _parse_forecast_with_gauge(
        station_id: str,
        payload: dict[str, Any],
    ) -> tuple[FloodForecast | None, str | None]:
        statuses = payload.get("floodStatuses") or payload.get("flood_statuses") or []
        if not statuses:
            return None, None

        best: FloodForecast | None = None
        best_gauge_id: str | None = None
        now = datetime.now(timezone.utc)
        for item in statuses:
            if not isinstance(item, dict):
                continue
            tier = _severity_to_tier(item.get("severity"))
            if tier is None:
                continue  # no signal: skip rather than treat as NORMAL
            issued_at = _parse_iso(item.get("issuedTime") or item.get("issued_time")) or now
            time_range = item.get("forecastTimeRange") or item.get("forecast_time_range") or {}
            peak_time = _parse_iso(
                item.get("peakTime")
                or item.get("peak_time")
                or time_range.get("end")
                or time_range.get("start")
                or time_range.get("endTime")
                or time_range.get("startTime")
            )
            if peak_time is not None:
                delta_days = max(1, min(14, int(round((peak_time - issued_at).total_seconds() / 86400.0))))
            else:
                delta_days = int(item.get("forecastDays") or item.get("forecast_days") or 5)
                peak_time = issued_at + timedelta(days=delta_days)

            discharge = item.get("forecastDischargeM3s") or item.get("dischargeM3s")
            confidence, quality_verified = _derive_confidence(item)
            trend = item.get("forecastTrend") or item.get("forecast_trend")
            gauge_id = item.get("gaugeId") or item.get("gauge_id")

            candidate = FloodForecast(
                station_id=station_id,
                issued_at=issued_at,
                forecast_days=max(1, min(14, delta_days)),
                peak_severity=tier,
                peak_time=peak_time,
                forecast_discharge_m3s=float(discharge) if discharge is not None else None,
                confidence=confidence,
                source="google_flood_hub",
                quality_verified=quality_verified,
                forecast_trend=str(trend).upper() if trend else None,
                sources=["google_flood_hub"],
            )
            if best is None or candidate.peak_severity.severity > best.peak_severity.severity:
                best = candidate
                best_gauge_id = str(gauge_id) if gauge_id else None
        return best, best_gauge_id
