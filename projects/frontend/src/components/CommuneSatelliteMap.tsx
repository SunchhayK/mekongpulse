"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import {
  api,
  type CommuneSatelliteState,
  type SatelliteLayer,
  type SatelliteLayerId,
} from "@/lib/api";
import {
  getGoogleMapsApiKey,
  LIGHT_RIVER_LAB_STYLES,
  loadGoogleMaps,
  subscribeGoogleMapsAuthFailure,
} from "@/lib/google-maps";
import { defaultBasemap, type SatelliteBasemapId } from "@/lib/pwa-utils";
import { SatelliteOpinionCard } from "./SatelliteOpinionCard";
import "./commune-satellite-map.css";

export interface CommuneSatelliteMapProps {
  communeCode: string;
}

type ActiveLayer = SatelliteLayerId | "none";
type BasemapId = SatelliteBasemapId;
type MapStatus = "loading" | "ready" | "missing-key" | "error";

const LAYER_ORDER: SatelliteLayerId[] = ["flood_extent", "dynamic_world", "optical_true_color"];
const BASEMAP_ORDER: BasemapId[] = ["hybrid", "satellite", "terrain", "light"];

const BASEMAP_CONFIG: Record<
  BasemapId,
  {
    mapTypeId: "hybrid" | "satellite" | "terrain" | "roadmap";
    styles: google.maps.MapTypeStyle[];
    lightBoundary: boolean;
  }
> = {
  hybrid: { mapTypeId: "hybrid", styles: [], lightBoundary: true },
  satellite: { mapTypeId: "satellite", styles: [], lightBoundary: true },
  terrain: { mapTypeId: "terrain", styles: [], lightBoundary: false },
  light: { mapTypeId: "roadmap", styles: LIGHT_RIVER_LAB_STYLES, lightBoundary: false },
};

function defaultLayerFor(data: CommuneSatelliteState | null): ActiveLayer {
  if (!data || data.gee_status !== "ready") return "none";
  for (const id of LAYER_ORDER) {
    const found = data.layers.find((layer) => layer.id === id && layer.available && layer.tile_url);
    if (found) return id;
  }
  return "none";
}

export function CommuneSatelliteMap({ communeCode }: CommuneSatelliteMapProps) {
  const t = useTranslations("Satellite");
  const locale = useLocale();

  const [data, setData] = useState<CommuneSatelliteState | null>(null);
  const [fetching, setFetching] = useState(true);
  const [fetchError, setFetchError] = useState(false);

  const [activeLayer, setActiveLayer] = useState<ActiveLayer>("none");
  const [opacity, setOpacity] = useState(0.75);
  const [basemap, setBasemap] = useState<BasemapId>(() => defaultBasemap());
  const [mapStatus, setMapStatus] = useState<MapStatus>(() =>
    getGoogleMapsApiKey() ? "loading" : "missing-key",
  );

  const canvasRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<google.maps.Map | null>(null);
  const mapsLibRef = useRef<google.maps.MapsLibrary | null>(null);
  const overlayRef = useRef<google.maps.ImageMapType | null>(null);
  const basemapRef = useRef<BasemapId>(basemap);
  const opacityRef = useRef(opacity);
  basemapRef.current = basemap;
  opacityRef.current = opacity;

  useEffect(() => {
    if (!communeCode) return;
    let cancelled = false;
    setFetching(true);
    setFetchError(false);
    setData(null);

    api
      .satellite(communeCode)
      .then((payload) => {
        if (cancelled) return;
        setData(payload);
        setActiveLayer(defaultLayerFor(payload));
      })
      .catch(() => {
        if (cancelled) return;
        setFetchError(true);
      })
      .finally(() => {
        if (!cancelled) setFetching(false);
      });

    return () => {
      cancelled = true;
    };
  }, [communeCode]);

  // Initialize Google Maps instance once we have data and a container.
  useEffect(() => {
    const container = canvasRef.current;
    if (!container || !data) return;
    if (!getGoogleMapsApiKey()) {
      setMapStatus("missing-key");
      return;
    }

    let cancelled = false;
    const unsubscribeAuth = subscribeGoogleMapsAuthFailure(() => {
      if (!cancelled) setMapStatus("error");
    });

    const center = data.center ?? { lat: 11.55, lng: 104.92 };

    loadGoogleMaps(locale)
      .then((mapsLib) => {
        if (cancelled || !canvasRef.current) return;
        mapsLibRef.current = mapsLib;

        let map = mapRef.current;
        if (!map) {
          const cfg = BASEMAP_CONFIG[basemap];
          map = new mapsLib.Map(canvasRef.current, {
            center,
            zoom: 12,
            mapTypeId: cfg.mapTypeId,
            styles: cfg.styles,
            mapTypeControl: false,
            streetViewControl: false,
            fullscreenControl: true,
            rotateControl: false,
            scaleControl: true,
            gestureHandling: "cooperative",
          });
          mapRef.current = map;
        }
        setMapStatus("ready");
      })
      .catch(() => {
        if (!cancelled) setMapStatus("error");
      });

    return () => {
      cancelled = true;
      unsubscribeAuth();
    };
    // Intentionally initialize once per commune data load; basemap & overlays sync in effects below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, locale]);

  // Tear down map ref on unmount.
  useEffect(() => {
    return () => {
      if (mapRef.current) {
        mapRef.current.overlayMapTypes.clear();
        mapRef.current = null;
      }
      mapsLibRef.current = null;
    };
  }, []);

  // Sync basemap style & boundary contrast.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || mapStatus !== "ready") return;
    const cfg = BASEMAP_CONFIG[basemap];
    map.setMapTypeId(cfg.mapTypeId);
    map.setOptions({ styles: cfg.styles });
    map.data.setStyle({
      strokeColor: cfg.lightBoundary ? "#ffffff" : "#213a63",
      strokeWeight: 2.5,
      strokeOpacity: 0.95,
      fillColor: "#213a63",
      fillOpacity: 0.04,
      clickable: false,
    });
  }, [basemap, mapStatus]);

  // Draw commune boundary polygon & fit bounds whenever commune data changes.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || mapStatus !== "ready" || !data) return;

    map.data.forEach((feature) => {
      map.data.remove(feature);
    });

    if (data.boundary_geojson) {
      try {
        map.data.addGeoJson({
          type: "Feature",
          geometry: data.boundary_geojson,
          properties: { code: data.commune_code },
        });
      } catch {
        // Ignore malformed GeoJSON; map still centers on bbox/center.
      }
    }

    const cfg = BASEMAP_CONFIG[basemapRef.current];
    map.data.setStyle({
      strokeColor: cfg.lightBoundary ? "#ffffff" : "#213a63",
      strokeWeight: 2.5,
      strokeOpacity: 0.95,
      fillColor: "#213a63",
      fillOpacity: 0.04,
      clickable: false,
    });

    if (data.bbox && data.bbox.length === 4) {
      const [minLng, minLat, maxLng, maxLat] = data.bbox;
      const bounds = new google.maps.LatLngBounds(
        { lat: minLat, lng: minLng },
        { lat: maxLat, lng: maxLng },
      );
      map.fitBounds(bounds, 28);
    } else if (data.center) {
      map.setCenter(data.center);
      map.setZoom(12);
    }
  }, [data, mapStatus]);

  const layerById = useMemo(() => {
    const map = new Map<SatelliteLayerId, SatelliteLayer>();
    for (const layer of data?.layers ?? []) {
      map.set(layer.id, layer);
    }
    return map;
  }, [data]);

  const selectedLayerObj = activeLayer === "none" ? null : (layerById.get(activeLayer) ?? null);

  // Sync Google Earth Engine XYZ tile overlay (opacity updates in-place below).
  useEffect(() => {
    const map = mapRef.current;
    const mapsLib = mapsLibRef.current;
    if (!map || !mapsLib || mapStatus !== "ready") return;

    overlayRef.current = null;
    map.overlayMapTypes.clear();
    if (!selectedLayerObj?.available || !selectedLayerObj.tile_url) return;

    const template = selectedLayerObj.tile_url;
    const overlay = new mapsLib.ImageMapType({
      name: selectedLayerObj.source,
      tileSize: new google.maps.Size(256, 256),
      opacity: opacityRef.current,
      getTileUrl: (coord, zoom) => {
        if (!coord) return "";
        return template
          .replace("{z}", String(zoom))
          .replace("{x}", String(coord.x))
          .replace("{y}", String(coord.y));
      },
    });
    overlayRef.current = overlay;
    map.overlayMapTypes.push(overlay);

    return () => {
      overlayRef.current = null;
      map.overlayMapTypes.clear();
    };
  }, [selectedLayerObj, mapStatus]);

  // Adjust overlay opacity smoothly without recreating or refetching tiles.
  useEffect(() => {
    overlayRef.current?.setOpacity(opacity);
  }, [opacity]);

  if (fetching) {
    return (
      <section className="surface surface--padded commune-sat-section" aria-label={t("title")}>
        <div className="commune-sat-header">
          <div>
            <h2 className="title-large section-title">{t("title")}</h2>
            <p className="body-small muted" style={{ margin: "4px 0 0" }}>
              {t("loading")}
            </p>
          </div>
        </div>
        <div className="shimmer" style={{ height: 340 }} aria-busy="true" />
      </section>
    );
  }

  if (fetchError || !data) {
    return (
      <section className="surface surface--padded commune-sat-section" aria-label={t("title")}>
        <h2 className="title-large section-title">{t("title")}</h2>
        <p className="commune-sat-notice body-small">{t("loadFailed")}</p>
      </section>
    );
  }

  const stats = data.stats;
  const floodedPct = stats?.flooded_area_pct ?? null;
  const floodedKm2 = stats?.flooded_area_km2 ?? null;
  const permPct = stats?.permanent_water_pct ?? null;
  const permKm2 = stats?.permanent_water_km2 ?? null;
  const latestPassDate =
    stats?.sar_scene_date ?? stats?.optical_scene_date ?? stats?.dynamic_world_date ?? null;
  const isFloodElevated = floodedPct !== null && floodedPct >= 5.0;

  return (
    <section className="surface surface--padded commune-sat-section" aria-label={t("title")}>
      <div className="commune-sat-header">
        <div>
          <h2 className="title-large section-title">{t("title")}</h2>
          <p className="body-small muted" style={{ margin: "4px 0 0" }}>
            {t("subtitle")}
          </p>
        </div>
        {data.area_sq_km != null && (
          <span className="status-pill label-small mono">
            {t("communeArea", { area: data.area_sq_km.toFixed(1) })}
          </span>
        )}
      </div>

      {stats && (
        <div className="commune-sat-metrics" role="list" aria-label={t("metricsAria")}>
          <div
            className={`commune-sat-metric${isFloodElevated ? " commune-sat-metric--alert" : ""}`}
            role="listitem"
          >
            <span className="label-small muted">{t("metricFlooded")}</span>
            <span className="commune-sat-metric-value mono">
              {floodedPct != null ? `${floodedPct.toFixed(1)}%` : "—"}
            </span>
            <span className="body-small muted">
              {floodedKm2 != null
                ? t("areaKm2", { km2: floodedKm2.toFixed(2) })
                : t("noRadarPass")}
            </span>
          </div>

          <div className="commune-sat-metric" role="listitem">
            <span className="label-small muted">{t("metricPermanentWater")}</span>
            <span className="commune-sat-metric-value mono">
              {permPct != null ? `${permPct.toFixed(1)}%` : "—"}
            </span>
            <span className="body-small muted">
              {permKm2 != null ? t("areaKm2", { km2: permKm2.toFixed(2) }) : t("jrcReference")}
            </span>
          </div>

          <div className="commune-sat-metric" role="listitem">
            <span className="label-small muted">{t("metricLatestPass")}</span>
            <span className="commune-sat-metric-value mono">{latestPassDate ?? "—"}</span>
            <span className="body-small muted">
              {stats.sar_scene_date
                ? t("sarPassCaption", { count: stats.sar_scene_count })
                : t("opticalPassCaption")}
            </span>
          </div>
        </div>
      )}

      {data.gee_status === "ready" && stats?.sar_scene_date && (
        <SatelliteOpinionCard communeCode={data.commune_code} sarSceneDate={stats.sar_scene_date} />
      )}

      {data.gee_status === "ready" && (
        <div className="commune-sat-controls">
          <div className="commune-sat-layer-bar" role="group" aria-label={t("layerSwitcherAria")}>
            {LAYER_ORDER.map((id) => {
              const layer = layerById.get(id);
              const available = Boolean(layer?.available && layer?.tile_url);
              return (
                <button
                  key={id}
                  type="button"
                  className="chip label-small"
                  aria-pressed={activeLayer === id}
                  disabled={!available}
                  onClick={() => setActiveLayer(id)}
                >
                  {t(`layers.${id}`)}
                </button>
              );
            })}
            <button
              type="button"
              className="chip label-small"
              aria-pressed={activeLayer === "none"}
              onClick={() => setActiveLayer("none")}
            >
              {t("layers.none")}
            </button>
          </div>

          {activeLayer !== "none" && (
            <label className="commune-sat-opacity label-small">
              <span>{t("opacityLabel", { pct: Math.round(opacity * 100) })}</span>
              <input
                type="range"
                min={0.15}
                max={1}
                step={0.05}
                value={opacity}
                onChange={(e) => setOpacity(Number(e.target.value))}
                aria-label={t("opacityAria")}
              />
            </label>
          )}
        </div>
      )}

      <div className="commune-sat-frame">
        <div
          ref={canvasRef}
          className="commune-sat-canvas"
          role="region"
          aria-label={t("mapAria", { name: data.name_kh || data.name_en })}
        />

        {mapStatus === "ready" && (
          <div className="commune-sat-basemap-switcher" role="group" aria-label={t("basemapAria")}>
            {BASEMAP_ORDER.map((id) => (
              <button
                key={id}
                type="button"
                className="basemap-option label-small"
                aria-pressed={basemap === id}
                onClick={() => setBasemap(id)}
              >
                {t(`basemaps.${id}`)}
              </button>
            ))}
          </div>
        )}

        {(mapStatus === "missing-key" || mapStatus === "error") && (
          <div className="commune-sat-fallback">
            <p className="commune-sat-fallback-card body-small">
              {mapStatus === "missing-key" ? t("missingApiKey") : t("mapLoadError")}
            </p>
          </div>
        )}

        <div className="commune-sat-legend body-small">
          {activeLayer === "flood_extent" && (
            <>
              <span className="commune-sat-legend-item">
                <span className="commune-sat-swatch commune-sat-swatch--flood" aria-hidden="true" />
                <span>{t("legendFlooded")}</span>
              </span>
              <span className="commune-sat-legend-item">
                <span className="commune-sat-swatch commune-sat-swatch--water" aria-hidden="true" />
                <span>{t("legendPermanentWater")}</span>
              </span>
            </>
          )}
          {activeLayer === "dynamic_world" && (
            <span className="commune-sat-legend-item">
              <span className="commune-sat-swatch commune-sat-swatch--dw" aria-hidden="true" />
              <span>{t("legendDynamicWorld")}</span>
            </span>
          )}
          {activeLayer === "optical_true_color" && (
            <span className="commune-sat-legend-item">
              <span>
                {t("legendOptical", {
                  date: stats?.optical_scene_date ?? "—",
                  cloud:
                    stats?.optical_cloud_pct != null ? `${stats.optical_cloud_pct.toFixed(0)}%` : "—",
                })}
              </span>
            </span>
          )}
          {data.has_boundary && (
            <span className="commune-sat-legend-item">
              <span className="commune-sat-swatch commune-sat-swatch--boundary" aria-hidden="true" />
              <span>{t("legendBoundary")}</span>
            </span>
          )}
          {!data.has_boundary && (
            <span className="commune-sat-legend-item">{t("estimatedBoundaryNote")}</span>
          )}
        </div>
      </div>

      {data.gee_status !== "ready" && (
        <p className="commune-sat-notice body-small" role="status">
          {data.gee_status === "unconfigured" ? t("geeUnconfigured") : t("geeUnavailable")}
        </p>
      )}

      <p className="body-small muted" style={{ margin: 0 }}>
        {t("attribution")}
      </p>
    </section>
  );
}
