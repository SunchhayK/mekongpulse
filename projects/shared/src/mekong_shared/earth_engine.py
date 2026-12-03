"""Google Earth Engine satellite flood & surface-water inspector for Cambodian communes.

Computes three toggleable near-real-time layers clipped to a commune boundary:
  1. ``flood_extent`` — Sentinel-1 SAR (COPERNICUS/S1_GRD, all-weather) flood
     detection compared against a dry-season baseline + JRC permanent water.
  2. ``dynamic_world`` — Google Dynamic World V1 (10m) water & flooded-vegetation
     probability overlay.
  3. ``optical_true_color`` — Sentinel-2 Harmonized (COPERNICUS/S2_SR_HARMONIZED)
     most recent low-cloud true-color composite.

Earth Engine initialization is strictly lazy and thread-safe so offline runs and
unit tests never hit the network. When credentials or a GCP project are missing,
``get_commune_satellite()`` still returns the commune's GeoJSON boundary, bbox,
and center with ``gee_status="unconfigured"`` so the map degrades gracefully.

``get_flood_thumbnails()`` renders the same Sentinel-1 VV inputs (dry-season
baseline and latest pass) as PNG thumbnails for the Gemini second opinion
(``satellite_inspector.py``); it returns ``None`` instead of raising.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from .cache import StateStore
from .config import Settings
from .logging_utils import log_event
from .pipeline import CommuneNotFound
from .spatial import Gazetteer

log = logging.getLogger("mekongpulse.earth_engine")

_EE_SCOPES = ["https://www.googleapis.com/auth/earthengine.readonly"]
_HIGH_VOLUME_URL = "https://earthengine-highvolume.googleapis.com"
_GEE_TIMEOUT_SECONDS = 45.0
_MAX_GEE_VERTICES = 400
_THUMBNAIL_DIMENSIONS = 512
# Same dB stretch for all thumbnails so water (<-16 dB) and land contrast cleanly.
_SAR_THUMB_VIS = {"min": -22, "max": -4}

SatelliteLayerId = Literal["flood_extent", "dynamic_world", "optical_true_color"]
GeeStatus = Literal["ready", "unconfigured", "unavailable"]


class SatelliteLayer(BaseModel):
    id: SatelliteLayerId
    tile_url: str | None = None
    acquisition_date: str | None = None
    source: str
    available: bool = False


class SatelliteStats(BaseModel):
    total_area_km2: float | None = None
    flooded_area_km2: float | None = None
    flooded_area_pct: float | None = None
    permanent_water_km2: float | None = None
    permanent_water_pct: float | None = None
    total_water_pct: float | None = None
    sar_scene_date: str | None = None
    sar_scene_count: int = 0
    optical_scene_date: str | None = None
    optical_cloud_pct: float | None = None
    dynamic_world_date: str | None = None


class FloodThumbnails(BaseModel):
    """Sentinel-1 VV PNGs of the commune bounding box, rendered identically."""

    baseline_png: bytes
    recent_png: bytes
    change_composite_png: bytes | None = None
    baseline_label: str
    recent_date: str | None = None


class CommuneSatelliteState(BaseModel):
    commune_code: str
    name_en: str
    name_kh: str
    center: dict[str, float] | None = None
    bbox: list[float] | None = None
    has_boundary: bool = False
    area_sq_km: float | None = None
    boundary_geojson: dict[str, Any] | None = None
    gee_status: GeeStatus
    gee_message: str | None = None
    cached: bool = False
    generated_at: datetime
    stats: SatelliteStats | None = None
    layers: list[SatelliteLayer] = Field(default_factory=list)


def _count_vertices(geom: Any) -> int:
    if geom is None:
        return 0
    geom_type = getattr(geom, "geom_type", "")
    if geom_type == "Polygon":
        total = len(geom.exterior.coords)
        for interior in geom.interiors:
            total += len(interior.coords)
        return total
    if geom_type == "MultiPolygon":
        return sum(_count_vertices(poly) for poly in geom.geoms)
    return 0


def _ms_to_iso_date(ms: Any) -> str | None:
    if ms is None:
        return None
    try:
        dt = datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc)
        return dt.strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return None


def _sanitize_error(exc: Exception) -> str:
    name = type(exc).__name__
    msg = str(exc).strip().splitlines()[0] if str(exc).strip() else name
    if len(msg) > 220:
        msg = msg[:217] + "..."
    return f"{name}: {msg}"


def _default_unavailable_layers() -> list[SatelliteLayer]:
    return [
        SatelliteLayer(
            id="flood_extent",
            source="Sentinel-1 SAR (COPERNICUS/S1_GRD)",
            available=False,
        ),
        SatelliteLayer(
            id="dynamic_world",
            source="Google Dynamic World V1",
            available=False,
        ),
        SatelliteLayer(
            id="optical_true_color",
            source="Sentinel-2 (COPERNICUS/S2_SR_HARMONIZED)",
            available=False,
        ),
    ]


def _commune_geometry(gazetteer: Gazetteer, commune_code: str):
    """(commune, geometry, boundary GeoJSON, simplified GEE GeoJSON, center)."""
    commune = gazetteer.get(commune_code)
    if commune is None:
        raise CommuneNotFound(commune_code)
    geom = gazetteer.boundary_geometry(commune_code)
    boundary_geojson = gazetteer.boundary_geojson(commune_code)
    gee_geojson = (
        gazetteer.boundary_geojson(commune_code, simplify_tolerance=0.0002)
        if geom is not None and _count_vertices(geom) > _MAX_GEE_VERTICES
        else boundary_geojson
    )
    center = (
        {"lat": round(commune.lat, 6), "lng": round(commune.lng, 6)}
        if commune.lat is not None and commune.lng is not None
        else (
            {"lat": round(geom.centroid.y, 6), "lng": round(geom.centroid.x, 6)}
            if geom is not None
            else None
        )
    )
    return commune, geom, boundary_geojson, gee_geojson, center


def _aoi_geometry(ee: Any, gee_geojson: dict[str, Any] | None, center: dict[str, float] | None):
    if gee_geojson is not None:
        return ee.Geometry(gee_geojson)
    if center is not None:
        return ee.Geometry.Point([center["lng"], center["lat"]]).buffer(2500)
    raise ValueError("Missing AOI geometry and center coordinates")


class EarthEngineService:
    """Thread-safe, lazily initialized Google Earth Engine service with StateStore caching."""

    def __init__(
        self,
        *,
        settings: Settings,
        state_store: StateStore | None = None,
        compute_fn: Callable[[str, dict[str, Any] | None, dict[str, float] | None], dict[str, Any]] | None = None,
        thumbnail_fn: Callable[
            [str, dict[str, Any] | None, dict[str, float] | None], FloodThumbnails | None
        ]
        | None = None,
    ) -> None:
        self._settings = settings
        self._state_store = state_store
        self._compute_fn = compute_fn
        self._thumbnail_fn = thumbnail_fn
        self._init_lock = threading.Lock()
        self._ee_initialized = False

    def _ensure_initialized(self) -> tuple[bool, GeeStatus, str | None]:
        if not self._settings.earth_engine_enabled:
            return False, "unconfigured", "Google Earth Engine integration is disabled."

        project_id = self._settings.resolved_earth_engine_project
        if not project_id:
            return (
                False,
                "unconfigured",
                "Earth Engine project is not configured (set EARTH_ENGINE_PROJECT or VERTEX_PROJECT).",
            )

        if self._ee_initialized:
            return True, "ready", None

        with self._init_lock:
            if self._ee_initialized:
                return True, "ready", None
            try:
                import ee
                import google.auth
                from google.oauth2 import service_account

                sa_file = self._settings.earth_engine_service_account_file
                if sa_file:
                    creds = service_account.Credentials.from_service_account_file(
                        sa_file,
                        scopes=_EE_SCOPES,
                    )
                else:
                    creds, _ = google.auth.default(scopes=_EE_SCOPES)

                try:
                    ee.Initialize(
                        credentials=creds,
                        project=project_id,
                        opt_url=_HIGH_VOLUME_URL,
                    )
                except Exception:  # noqa: BLE001 - fallback to standard endpoint if highvolume rejects
                    ee.Initialize(credentials=creds, project=project_id)

                self._ee_initialized = True
                log_event(log, "EARTH_ENGINE_INITIALIZED", project=project_id)
                return True, "ready", None
            except Exception as exc:  # noqa: BLE001
                err_text = _sanitize_error(exc)
                is_missing_creds = (
                    "DefaultCredentialsError" in err_text
                    or "FileNotFoundError" in err_text
                    or "Could not automatically determine credentials" in err_text
                )
                status: GeeStatus = "unconfigured" if is_missing_creds else "unavailable"
                log_event(
                    log,
                    "EARTH_ENGINE_INIT_FAILED",
                    project=project_id,
                    status=status,
                    error=err_text,
                )
                return False, status, err_text

    async def get_commune_satellite(
        self,
        gazetteer: Gazetteer,
        commune_code: str,
        *,
        as_of: datetime | None = None,
    ) -> CommuneSatelliteState:
        """Live snapshot, or a historical replay ending at `as_of` (UTC) when given."""
        commune, geom, boundary_geojson, gee_geojson, center = _commune_geometry(
            gazetteer, commune_code
        )
        has_boundary = geom is not None
        bbox = gazetteer.bbox(commune_code)
        area_sq_km = gazetteer.area_sq_km(commune_code)

        cache_key = f"gee:commune:{commune_code}"
        if as_of is not None:
            cache_key += f":{as_of.date().isoformat()}"
        if self._state_store is not None:
            cached_raw = await self._state_store.get_json(cache_key)
            if isinstance(cached_raw, dict):
                try:
                    cached_model = CommuneSatelliteState.model_validate(cached_raw)
                    return cached_model.model_copy(update={"cached": True})
                except Exception:  # noqa: BLE001
                    pass

        now = datetime.now(timezone.utc)
        base_kwargs: dict[str, Any] = {
            "commune_code": commune.code,
            "name_en": commune.name_en,
            "name_kh": commune.name_kh,
            "center": center,
            "bbox": bbox,
            "has_boundary": has_boundary,
            "area_sq_km": area_sq_km,
            "boundary_geojson": boundary_geojson,
            "generated_at": now,
        }

        if self._compute_fn is None:
            ok, status, msg = await asyncio.to_thread(self._ensure_initialized)
            if not ok:
                return CommuneSatelliteState(
                    **base_kwargs,
                    gee_status=status,
                    gee_message=msg,
                    layers=_default_unavailable_layers(),
                )

        if gee_geojson is None and center is None:
            return CommuneSatelliteState(
                **base_kwargs,
                gee_status="unavailable",
                gee_message="Commune has neither boundary geometry nor centroid coordinates.",
                layers=_default_unavailable_layers(),
            )

        runner = self._compute_fn or self._compute_gee_snapshot
        # `as_of` is passed only for replays so live runners keep their 3-arg shape.
        args = (commune.code, gee_geojson, center) + ((as_of,) if as_of is not None else ())
        try:
            computed = await asyncio.wait_for(
                asyncio.to_thread(runner, *args),
                timeout=_GEE_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            log_event(log, "EARTH_ENGINE_TIMEOUT", commune=commune.code)
            return CommuneSatelliteState(
                **base_kwargs,
                gee_status="unavailable",
                gee_message="Earth Engine request timed out. Please try again shortly.",
                layers=_default_unavailable_layers(),
            )
        except Exception as exc:  # noqa: BLE001
            err_text = _sanitize_error(exc)
            log_event(log, "EARTH_ENGINE_COMPUTE_FAILED", commune=commune.code, error=err_text)
            return CommuneSatelliteState(
                **base_kwargs,
                gee_status="unavailable",
                gee_message=err_text,
                layers=_default_unavailable_layers(),
            )

        stats_raw = computed.get("stats")
        stats = (
            stats_raw
            if isinstance(stats_raw, SatelliteStats)
            else (SatelliteStats.model_validate(stats_raw) if isinstance(stats_raw, dict) else None)
        )
        layers_raw = computed.get("layers") or []
        layers = [
            layer if isinstance(layer, SatelliteLayer) else SatelliteLayer.model_validate(layer)
            for layer in layers_raw
        ]
        if not layers:
            layers = _default_unavailable_layers()

        any_available = any(layer.available for layer in layers)
        state = CommuneSatelliteState(
            **base_kwargs,
            gee_status="ready" if any_available else "unavailable",
            gee_message=computed.get("message")
            or (None if any_available else "No recent satellite passes found for this commune."),
            cached=False,
            stats=stats,
            layers=layers,
        )

        if state.gee_status == "ready" and self._state_store is not None:
            await self._state_store.set_json(
                cache_key,
                state.model_dump(mode="json"),
                ttl_seconds=self._settings.earth_engine_cache_ttl_seconds,
            )

        return state

    async def get_flood_thumbnails(
        self,
        gazetteer: Gazetteer,
        commune_code: str,
        *,
        as_of: datetime | None = None,
    ) -> FloodThumbnails | None:
        """Baseline + recent (or `as_of` replay) Sentinel-1 PNGs; None when EE cannot provide them."""
        _, _, _, gee_geojson, center = _commune_geometry(gazetteer, commune_code)
        if gee_geojson is None and center is None:
            return None
        if self._thumbnail_fn is None:
            ok, _, _ = await asyncio.to_thread(self._ensure_initialized)
            if not ok:
                return None
        runner = self._thumbnail_fn or self._compute_flood_thumbnails
        args = (commune_code, gee_geojson, center) + ((as_of,) if as_of is not None else ())
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(runner, *args),
                timeout=_GEE_TIMEOUT_SECONDS,
            )
        except Exception as exc:  # noqa: BLE001 - timeouts included; callers degrade
            log_event(
                log,
                "EARTH_ENGINE_THUMBNAIL_FAILED",
                commune=commune_code,
                error=_sanitize_error(exc),
            )
            return None

    def _sentinel1_inputs(self, ee: Any, aoi: Any, now: datetime):
        """Recent VV collection (widened to 30 days when empty), its size, the
        dry-season (Jan 1 - Apr 15) baseline collection, and the baseline label."""
        end_str = (now + timedelta(days=1)).strftime("%Y-%m-%d")
        sar_days = max(6, self._settings.earth_engine_sar_window_days)
        s1_base = (
            ee.ImageCollection("COPERNICUS/S1_GRD")
            .filterBounds(aoi)
            .filter(ee.Filter.eq("instrumentMode", "IW"))
            .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
            .select("VV")
        )
        recent_start = (now - timedelta(days=sar_days)).strftime("%Y-%m-%d")
        recent_s1 = s1_base.filterDate(recent_start, end_str)

        sar_count = int(recent_s1.size().getInfo() or 0)
        if sar_count == 0 and sar_days < 30:
            recent_start = (now - timedelta(days=30)).strftime("%Y-%m-%d")
            recent_s1 = s1_base.filterDate(recent_start, end_str)
            sar_count = int(recent_s1.size().getInfo() or 0)

        dry_year = now.year if now.month >= 4 else now.year - 1
        dry_s1 = s1_base.filterDate(f"{dry_year}-01-01", f"{dry_year}-04-15")
        dry_label = f"{dry_year}-01-01 to {dry_year}-04-15 dry-season median"
        return recent_s1, sar_count, dry_s1, dry_label

    def _compute_flood_thumbnails(
        self,
        commune_code: str,
        gee_geojson: dict[str, Any] | None,
        center: dict[str, float] | None,
        as_of: datetime | None = None,
    ) -> FloodThumbnails | None:
        import ee
        import httpx

        aoi = _aoi_geometry(ee, gee_geojson, center)
        now = as_of or datetime.now(timezone.utc)
        recent_s1, sar_count, dry_s1, dry_label = self._sentinel1_inputs(ee, aoi, now)
        if sar_count == 0 or int(dry_s1.size().getInfo() or 0) == 0:
            return None

        recent_sorted = recent_s1.sort("system:time_start", False)
        recent_vv = recent_sorted.mosaic().focal_median(30, "circle", "meters")
        dry_vv = dry_s1.median().focal_median(30, "circle", "meters")
        # 2 px yellow polygon border so the analyst focuses strictly inside the commune.
        boundary_overlay = (
            ee.Image()
            .byte()
            .paint(ee.FeatureCollection([ee.Feature(aoi)]), 1, 2)
            .visualize(min=0, max=1, palette=["000000", "ffff00"])
        )
        # Unclipped bounding box: masked (transparent) pixels would read as water.
        baseline_img = (
            ee.Image.cat([dry_vv, dry_vv, dry_vv])
            .visualize(**_SAR_THUMB_VIS)
            .blend(boundary_overlay)
        )
        recent_img = (
            ee.Image.cat([recent_vv, recent_vv, recent_vv])
            .visualize(**_SAR_THUMB_VIS)
            .blend(boundary_overlay)
        )
        # Standard UNOSAT/ESA multi-temporal SAR RGB composite (R=dry, G=recent, B=recent):
        # newly dark floodwater appears red; permanent water stays black; receding/crops cyan.
        composite_img = (
            ee.Image.cat([dry_vv, recent_vv, recent_vv])
            .visualize(**_SAR_THUMB_VIS)
            .blend(boundary_overlay)
        )
        params = {
            "dimensions": _THUMBNAIL_DIMENSIONS,
            "region": aoi.bounds(),
            "format": "png",
        }
        baseline_url = baseline_img.getThumbURL(params)
        recent_url = recent_img.getThumbURL(params)
        composite_url = composite_img.getThumbURL(params)
        recent_date = _ms_to_iso_date(recent_sorted.first().get("system:time_start").getInfo())

        with httpx.Client(timeout=_GEE_TIMEOUT_SECONDS) as http:
            baseline = http.get(baseline_url)
            baseline.raise_for_status()
            recent = http.get(recent_url)
            recent.raise_for_status()
            composite = http.get(composite_url)
            composite.raise_for_status()

        log_event(
            log,
            "EARTH_ENGINE_THUMBNAILS_COMPUTED",
            commune=commune_code,
            sar_date=recent_date,
            baseline_bytes=len(baseline.content),
            recent_bytes=len(recent.content),
            composite_bytes=len(composite.content),
        )
        return FloodThumbnails(
            baseline_png=baseline.content,
            recent_png=recent.content,
            change_composite_png=composite.content,
            baseline_label=dry_label,
            recent_date=recent_date,
        )

    def _compute_gee_snapshot(
        self,
        commune_code: str,
        gee_geojson: dict[str, Any] | None,
        center: dict[str, float] | None,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        import ee

        aoi = _aoi_geometry(ee, gee_geojson, center)
        now = as_of or datetime.now(timezone.utc)
        end_str = (now + timedelta(days=1)).strftime("%Y-%m-%d")

        # --- 1. Sentinel-1 SAR flood detection (all-weather) --------------
        recent_s1, sar_count, dry_s1, _ = self._sentinel1_inputs(ee, aoi, now)

        stats_data: dict[str, Any] = {"sar_scene_count": sar_count}
        flood_layer = SatelliteLayer(
            id="flood_extent",
            source="Sentinel-1 SAR (COPERNICUS/S1_GRD)",
            available=False,
        )

        if sar_count > 0:
            recent_sorted = recent_s1.sort("system:time_start", False)
            recent_vv = recent_sorted.mosaic().focal_median(30, "circle", "meters").clip(aoi)
            permanent_water = (
                ee.Image("JRC/GSW1_4/GlobalSurfaceWater")
                .select("occurrence")
                .unmask(0)
                .gte(75)
                .clip(aoi)
            )
            current_water = recent_vv.lt(-16.0)

            dry_count = int(dry_s1.size().getInfo() or 0)
            if dry_count > 0:
                dry_vv = dry_s1.median().focal_median(30, "circle", "meters").clip(aoi)
                flood_mask = (
                    current_water
                    .And(permanent_water.Not())
                    .And(dry_vv.subtract(recent_vv).gt(2.5))
                )
            else:
                flood_mask = current_water.And(permanent_water.Not())

            # Class 1 = permanent water, Class 2 = newly detected floodwater
            class_img = (
                ee.Image(0)
                .where(permanent_water, 1)
                .where(flood_mask, 2)
                .clip(aoi)
                .selfMask()
            )
            flood_map = class_img.getMapId(
                {"min": 1, "max": 2, "palette": ["0369a1", "ea580c"]}
            )
            flood_tile_url = flood_map["tile_fetcher"].url_format

            pixel_area = ee.Image.pixelArea()
            area_img = ee.Image.cat(
                [
                    pixel_area.rename("total"),
                    pixel_area.updateMask(permanent_water).rename("permanent"),
                    pixel_area.updateMask(flood_mask).rename("flooded"),
                ]
            )
            area_stats = area_img.reduceRegion(
                reducer=ee.Reducer.sum(),
                geometry=aoi,
                scale=30,
                maxPixels=1e8,
                bestEffort=True,
            )
            sar_meta = ee.Dictionary(
                {
                    "latest_time": recent_sorted.first().get("system:time_start"),
                    "areas": area_stats,
                }
            ).getInfo() or {}

            sar_date = _ms_to_iso_date(sar_meta.get("latest_time"))
            areas = sar_meta.get("areas") or {}
            total_m2 = float(areas.get("total") or 0.0)
            perm_m2 = float(areas.get("permanent") or 0.0)
            flood_m2 = float(areas.get("flooded") or 0.0)

            stats_data["sar_scene_date"] = sar_date
            if total_m2 > 0:
                total_km2 = round(total_m2 / 1e6, 2)
                perm_km2 = round(perm_m2 / 1e6, 2)
                flood_km2 = round(flood_m2 / 1e6, 2)
                perm_pct = round(min(100.0, (perm_m2 / total_m2) * 100.0), 1)
                flood_pct = round(min(100.0, (flood_m2 / total_m2) * 100.0), 1)
                stats_data.update(
                    {
                        "total_area_km2": total_km2,
                        "permanent_water_km2": perm_km2,
                        "permanent_water_pct": perm_pct,
                        "flooded_area_km2": flood_km2,
                        "flooded_area_pct": flood_pct,
                        "total_water_pct": round(min(100.0, perm_pct + flood_pct), 1),
                    }
                )

            flood_layer = SatelliteLayer(
                id="flood_extent",
                tile_url=flood_tile_url,
                acquisition_date=sar_date,
                source="Sentinel-1 SAR (COPERNICUS/S1_GRD)",
                available=True,
            )

        # --- 2. Google Dynamic World V1 (10m water + flooded vegetation) --
        opt_days = max(10, self._settings.earth_engine_optical_window_days)
        dw_base = ee.ImageCollection("GOOGLE/DYNAMICWORLD/V1").filterBounds(aoi)
        dw_start = (now - timedelta(days=opt_days)).strftime("%Y-%m-%d")
        dw_col = dw_base.filterDate(dw_start, end_str)
        dw_count = int(dw_col.size().getInfo() or 0)
        if dw_count == 0 and opt_days < 90:
            dw_start = (now - timedelta(days=90)).strftime("%Y-%m-%d")
            dw_col = dw_base.filterDate(dw_start, end_str)
            dw_count = int(dw_col.size().getInfo() or 0)

        dw_layer = SatelliteLayer(
            id="dynamic_world",
            source="Google Dynamic World V1",
            available=False,
        )
        if dw_count > 0:
            dw_sorted = dw_col.sort("system:time_start", False)
            dw_date = _ms_to_iso_date(dw_sorted.first().get("system:time_start").getInfo())
            water_prob = (
                dw_col.select(["water", "flooded_vegetation"])
                .mean()
                .reduce(ee.Reducer.sum())
                .clamp(0, 1)
                .clip(aoi)
            )
            dw_vis = water_prob.updateMask(water_prob.gte(0.30))
            dw_map = dw_vis.getMapId(
                {"min": 0.3, "max": 1.0, "palette": ["38bdf8", "0284c7", "1e3a8a"]}
            )
            stats_data["dynamic_world_date"] = dw_date
            dw_layer = SatelliteLayer(
                id="dynamic_world",
                tile_url=dw_map["tile_fetcher"].url_format,
                acquisition_date=dw_date,
                source="Google Dynamic World V1",
                available=True,
            )

        # --- 3. Sentinel-2 Harmonized true-color optical ------------------
        s2_base = ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(aoi)
        s2_start = (now - timedelta(days=opt_days)).strftime("%Y-%m-%d")
        s2_col = s2_base.filterDate(s2_start, end_str).filter(
            ee.Filter.lte("CLOUDY_PIXEL_PERCENTAGE", 35)
        )
        s2_count = int(s2_col.size().getInfo() or 0)
        if s2_count == 0:
            s2_start_90 = (now - timedelta(days=90)).strftime("%Y-%m-%d")
            s2_col = s2_base.filterDate(s2_start_90, end_str).filter(
                ee.Filter.lte("CLOUDY_PIXEL_PERCENTAGE", 35)
            )
            s2_count = int(s2_col.size().getInfo() or 0)
        if s2_count == 0:
            s2_start_90 = (now - timedelta(days=90)).strftime("%Y-%m-%d")
            s2_col = s2_base.filterDate(s2_start_90, end_str).filter(
                ee.Filter.lte("CLOUDY_PIXEL_PERCENTAGE", 60)
            )
            s2_count = int(s2_col.size().getInfo() or 0)

        s2_layer = SatelliteLayer(
            id="optical_true_color",
            source="Sentinel-2 (COPERNICUS/S2_SR_HARMONIZED)",
            available=False,
        )
        if s2_count > 0:
            s2_sorted = s2_col.sort("system:time_start", False)
            s2_first = s2_sorted.first()
            s2_meta = ee.Dictionary(
                {
                    "time": s2_first.get("system:time_start"),
                    "cloud": s2_first.get("CLOUDY_PIXEL_PERCENTAGE"),
                }
            ).getInfo() or {}
            s2_date = _ms_to_iso_date(s2_meta.get("time"))
            cloud_raw = s2_meta.get("cloud")
            cloud_pct = round(float(cloud_raw), 1) if cloud_raw is not None else None

            s2_img = s2_sorted.limit(3).median().clip(aoi)
            s2_map = s2_img.getMapId(
                {"bands": ["B4", "B3", "B2"], "min": 0, "max": 3000, "gamma": 1.25}
            )
            stats_data["optical_scene_date"] = s2_date
            stats_data["optical_cloud_pct"] = cloud_pct
            s2_layer = SatelliteLayer(
                id="optical_true_color",
                tile_url=s2_map["tile_fetcher"].url_format,
                acquisition_date=s2_date,
                source="Sentinel-2 (COPERNICUS/S2_SR_HARMONIZED)",
                available=True,
            )

        log_event(
            log,
            "EARTH_ENGINE_SNAPSHOT_COMPUTED",
            commune=commune_code,
            sar_scenes=sar_count,
            flooded_pct=stats_data.get("flooded_area_pct"),
            dw_available=dw_layer.available,
            s2_available=s2_layer.available,
        )
        return {
            "stats": SatelliteStats(**stats_data),
            "layers": [flood_layer, dw_layer, s2_layer],
        }
