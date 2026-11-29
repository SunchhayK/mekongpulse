"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { CommuneRiskRow, StationTelemetry } from "@/lib/api";
import cambodiaOutline from "@/lib/cambodia-outline.json";
import { formatMeters, KH_BBOX, TIER_META, TIER_ORDER, tierSeverity } from "@/lib/design";
import { pointInRings, ringsBBox, type LngLatRing } from "@/lib/geo";
import {
  getGoogleMapsApiKey,
  LIGHT_RIVER_LAB_STYLES,
  loadGoogleMaps,
  subscribeGoogleMapsAuthFailure,
} from "@/lib/google-maps";
import "./basin-map.css";

export interface BasinMapProps {
  communes: CommuneRiskRow[];
  stations: StationTelemetry[];
  selectedStationId?: string;
  onSelectCommune: (communeCode: string) => void;
  onSelectStation?: (stationId: string) => void;
}

type BasemapStyle = "light" | "streets" | "terrain";
type MapStatus = "loading" | "ready" | "missing-key" | "error";
type PositionedCommune = CommuneRiskRow & { lat: number; lng: number };

interface TooltipState {
  text: string;
  x: number;
  y: number;
}

interface ElevatedEntry {
  row: PositionedCommune;
  latLng: google.maps.LatLng;
  color: string;
  severity: number;
  tooltip: string;
}

interface StationEntry {
  station: StationTelemetry;
  latLng: google.maps.LatLng;
  selected: boolean;
  label: string;
}

interface OverlayData {
  normalPoints: google.maps.LatLng[];
  elevated: ElevatedEntry[];
  stations: StationEntry[];
  normalColor: string;
  outlineColor: string;
  paperColor: string;
}

interface BasinOverlayHandle {
  setMap: (map: google.maps.Map | null) => void;
  updateData: (next: OverlayData) => void;
  redraw: () => void;
  maybeRedrawOnDrift: () => void;
  hitTestElevated: (
    latLng: google.maps.LatLng,
    maxDistancePx: number,
  ) => { entry: ElevatedEntry; x: number; y: number } | null;
}

const BASEMAPS: Record<
  BasemapStyle,
  {
    labelKey: "basemapLight" | "basemapStreets" | "basemapTerrain";
    mapTypeId: "roadmap" | "terrain";
    styles: google.maps.MapTypeStyle[];
  }
> = {
  light: {
    labelKey: "basemapLight",
    mapTypeId: "roadmap",
    styles: LIGHT_RIVER_LAB_STYLES,
  },
  streets: {
    labelKey: "basemapStreets",
    mapTypeId: "roadmap",
    styles: [],
  },
  terrain: {
    labelKey: "basemapTerrain",
    mapTypeId: "terrain",
    styles: [],
  },
};

const BASEMAP_ORDER: BasemapStyle[] = ["light", "streets", "terrain"];

const CAMBODIA_RINGS = cambodiaOutline.rings as LngLatRing[];

// Country extent from the outline itself, so the initial view frames the
// landmass rather than the commune point cloud. KH_BBOX is looser (it spans
// empty Gulf) and only sets the pan bounds.
const COUNTRY_BOUNDS = ringsBBox(CAMBODIA_RINGS);

const KH_CENTER = {
  lat: (KH_BBOX.minLat + KH_BBOX.maxLat) / 2,
  lng: (KH_BBOX.minLng + KH_BBOX.maxLng) / 2,
};

// How far past the country edge the user may pan, in degrees.
const PAN_MARGIN = 0.75;

const MAX_BOUNDS = {
  south: KH_BBOX.minLat - PAN_MARGIN,
  west: KH_BBOX.minLng - PAN_MARGIN,
  north: KH_BBOX.maxLat + PAN_MARGIN,
  east: KH_BBOX.maxLng + PAN_MARGIN,
};

function cssColor(value: string): string {
  if (!value.startsWith("var(")) return value;
  const property = value.slice(4, -1).trim();
  return getComputedStyle(document.documentElement).getPropertyValue(property).trim() || value;
}

function createBasinOverlay(
  mapsLib: google.maps.MapsLibrary,
  container: HTMLDivElement,
  outlineRings: google.maps.LatLng[][],
  callbacks: {
    onHoverStation: (label: string, x: number, y: number) => void;
    onLeaveStation: () => void;
    onSelectStation: (stationId: string) => void;
  },
): BasinOverlayHandle {
  class BasinOverlay extends mapsLib.OverlayView {
    private canvas: HTMLCanvasElement | null = null;
    private stationLayer: HTMLDivElement | null = null;
    private stationButtons: Array<{
      latLng: google.maps.LatLng;
      button: HTMLButtonElement;
    }> = [];
    private projectedElevated: Array<{
      entry: ElevatedEntry;
      x: number;
      y: number;
    }> = [];
    private lastCenterDiv: { x: number; y: number } | null = null;
    private data: OverlayData = {
      normalPoints: [],
      elevated: [],
      stations: [],
      normalColor: "#64748b",
      outlineColor: "#213a63",
      paperColor: "#ffffff",
    };

    onAdd(): void {
      const panes = this.getPanes();
      if (!panes) return;

      const canvas = document.createElement("canvas");
      canvas.style.position = "absolute";
      canvas.style.pointerEvents = "none";
      panes.overlayLayer.appendChild(canvas);
      this.canvas = canvas;

      const stationLayer = document.createElement("div");
      stationLayer.className = "basin-station-layer";
      panes.overlayMouseTarget.appendChild(stationLayer);
      this.stationLayer = stationLayer;

      this.rebuildStations();
    }

    onRemove(): void {
      this.canvas?.remove();
      this.canvas = null;
      this.stationLayer?.remove();
      this.stationLayer = null;
      this.stationButtons = [];
      this.projectedElevated = [];
      this.lastCenterDiv = null;
    }

    updateData(next: OverlayData): void {
      this.data = next;
      this.rebuildStations();
      this.draw();
    }

    redraw(): void {
      this.draw();
    }

    maybeRedrawOnDrift(): void {
      if (!this.lastCenterDiv) return;
      const projection = this.getProjection();
      const map = this.getMap() as google.maps.Map | null;
      const center = map?.getCenter();
      if (!projection || !center) return;
      const centerDiv = projection.fromLatLngToDivPixel(center);
      if (!centerDiv) return;
      const maxDriftX = container.clientWidth * 0.35;
      const maxDriftY = container.clientHeight * 0.35;
      if (
        Math.abs(centerDiv.x - this.lastCenterDiv.x) > maxDriftX ||
        Math.abs(centerDiv.y - this.lastCenterDiv.y) > maxDriftY
      ) {
        this.draw();
      }
    }

    hitTestElevated(
      latLng: google.maps.LatLng,
      maxDistancePx: number,
    ): { entry: ElevatedEntry; x: number; y: number } | null {
      const projection = this.getProjection();
      if (!projection || this.projectedElevated.length === 0) return null;
      const cursor = projection.fromLatLngToDivPixel(latLng);
      if (!cursor) return null;

      const maxDistSq = maxDistancePx * maxDistancePx;
      let best: { entry: ElevatedEntry; distSq: number } | null = null;
      for (const item of this.projectedElevated) {
        const dx = item.x - cursor.x;
        const dy = item.y - cursor.y;
        const distSq = dx * dx + dy * dy;
        if (distSq > maxDistSq) continue;
        if (
          !best ||
          item.entry.severity > best.entry.severity ||
          (item.entry.severity === best.entry.severity && distSq < best.distSq)
        ) {
          best = { entry: item.entry, distSq };
        }
      }
      if (!best) return null;
      const containerPt = projection.fromLatLngToContainerPixel(best.entry.latLng);
      if (!containerPt) return null;
      return { entry: best.entry, x: containerPt.x, y: containerPt.y };
    }

    private rebuildStations(): void {
      const layer = this.stationLayer;
      if (!layer) return;
      layer.textContent = "";
      this.stationButtons = [];

      for (const entry of this.data.stations) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `basin-station-icon${entry.selected ? " is-selected" : ""}`;
        button.setAttribute("aria-label", entry.label);
        button.setAttribute("aria-pressed", entry.selected ? "true" : "false");
        button.title = entry.label;

        const diamond = document.createElement("span");
        diamond.className = "basin-station-diamond";
        diamond.setAttribute("aria-hidden", "true");
        button.appendChild(diamond);

        mapsLib.OverlayView.preventMapHitsAndGesturesFrom(button);

        const showTooltip = () => {
          const projection = this.getProjection();
          const pt = projection?.fromLatLngToContainerPixel(entry.latLng);
          if (pt) callbacks.onHoverStation(entry.label, pt.x, pt.y);
        };
        button.addEventListener("mouseenter", showTooltip);
        button.addEventListener("focus", showTooltip);
        button.addEventListener("mouseleave", callbacks.onLeaveStation);
        button.addEventListener("blur", callbacks.onLeaveStation);
        button.addEventListener("click", () => callbacks.onSelectStation(entry.station.station_id));

        layer.appendChild(button);
        this.stationButtons.push({ latLng: entry.latLng, button });
      }
    }

    draw(): void {
      const projection = this.getProjection();
      const map = this.getMap() as google.maps.Map | null;
      const canvas = this.canvas;
      if (!projection || !map || !canvas) return;

      const center = map.getCenter();
      const width = container.clientWidth;
      const height = container.clientHeight;
      if (!center || width === 0 || height === 0) return;

      const centerDiv = projection.fromLatLngToDivPixel(center);
      if (!centerDiv) return;
      this.lastCenterDiv = { x: centerDiv.x, y: centerDiv.y };

      const padX = width * 0.5;
      const padY = height * 0.5;
      const canvasLeft = Math.round(centerDiv.x - width / 2 - padX);
      const canvasTop = Math.round(centerDiv.y - height / 2 - padY);
      const canvasW = Math.round(width + padX * 2);
      const canvasH = Math.round(height + padY * 2);
      const dpr = Math.min(window.devicePixelRatio || 1, 2);

      canvas.style.left = `${canvasLeft}px`;
      canvas.style.top = `${canvasTop}px`;
      canvas.style.width = `${canvasW}px`;
      canvas.style.height = `${canvasH}px`;
      canvas.width = Math.round(canvasW * dpr);
      canvas.height = Math.round(canvasH * dpr);

      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, canvasW, canvasH);

      // 1. NORMAL communes (non-interactive background cloud)
      if (this.data.normalPoints.length > 0) {
        ctx.save();
        ctx.globalAlpha = 0.35;
        ctx.fillStyle = this.data.normalColor;
        ctx.beginPath();
        for (const latLng of this.data.normalPoints) {
          const pt = projection.fromLatLngToDivPixel(latLng);
          if (!pt) continue;
          const x = pt.x - canvasLeft;
          const y = pt.y - canvasTop;
          if (x < -8 || x > canvasW + 8 || y < -8 || y > canvasH + 8) continue;
          ctx.moveTo(x + 2.5, y);
          ctx.arc(x, y, 2.5, 0, Math.PI * 2);
        }
        ctx.fill();
        ctx.restore();
      }

      // 2. Cambodia national outline
      ctx.save();
      ctx.globalAlpha = 0.55;
      ctx.strokeStyle = this.data.outlineColor;
      ctx.lineWidth = 1.5;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.beginPath();
      for (const ring of outlineRings) {
        let started = false;
        for (const latLng of ring) {
          const pt = projection.fromLatLngToDivPixel(latLng);
          if (!pt) continue;
          const x = pt.x - canvasLeft;
          const y = pt.y - canvasTop;
          if (!started) {
            ctx.moveTo(x, y);
            started = true;
          } else {
            ctx.lineTo(x, y);
          }
        }
      }
      ctx.stroke();
      ctx.restore();

      // 3. Elevated communes (interactive dots)
      this.projectedElevated = [];
      if (this.data.elevated.length > 0) {
        ctx.save();
        ctx.globalAlpha = 1;
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = this.data.paperColor;
        for (const entry of this.data.elevated) {
          const pt = projection.fromLatLngToDivPixel(entry.latLng);
          if (!pt) continue;
          this.projectedElevated.push({ entry, x: pt.x, y: pt.y });
          const x = pt.x - canvasLeft;
          const y = pt.y - canvasTop;
          if (x < -12 || x > canvasW + 12 || y < -12 || y > canvasH + 12) continue;
          ctx.beginPath();
          ctx.arc(x, y, 5.5, 0, Math.PI * 2);
          ctx.fillStyle = entry.color;
          ctx.fill();
          ctx.stroke();
        }
        ctx.restore();
      }

      // 4. River station diamond buttons
      for (const item of this.stationButtons) {
        const pt = projection.fromLatLngToDivPixel(item.latLng);
        if (!pt) continue;
        item.button.style.left = `${pt.x}px`;
        item.button.style.top = `${pt.y}px`;
      }
    }
  }

  return new BasinOverlay();
}

export function BasinMap({
  communes,
  stations,
  selectedStationId,
  onSelectCommune,
  onSelectStation,
}: BasinMapProps) {
  const t = useTranslations("Map");
  const tierT = useTranslations("Tier");
  const locale = useLocale();
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<google.maps.Map | null>(null);
  const overlayRef = useRef<BasinOverlayHandle | null>(null);
  const fittedRef = useRef(false);
  const pointerActiveRef = useRef(false);
  const handlersRef = useRef({ onSelectCommune, onSelectStation });
  const [mapEpoch, setMapEpoch] = useState(0);
  const [basemap, setBasemap] = useState<BasemapStyle>("light");
  const [status, setStatus] = useState<MapStatus>(() =>
    getGoogleMapsApiKey() ? "loading" : "missing-key",
  );
  const [tooltip, setTooltip] = useState<TooltipState | null>(null);

  const positioned = useMemo(
    () =>
      communes.filter(
        (row): row is PositionedCommune =>
          row.lat != null && row.lng != null && pointInRings(row.lat, row.lng, CAMBODIA_RINGS),
      ),
    [communes],
  );

  useEffect(() => {
    handlersRef.current = { onSelectCommune, onSelectStation };
  }, [onSelectCommune, onSelectStation]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || mapRef.current) return;

    if (!getGoogleMapsApiKey()) {
      setStatus("missing-key");
      return;
    }

    let disposed = false;
    const listeners: google.maps.MapsEventListener[] = [];
    const unsubscribeAuthFailure = subscribeGoogleMapsAuthFailure(() => {
      if (!disposed) setStatus("error");
    });

    void (async () => {
      try {
        const mapsLib = await loadGoogleMaps(locale);
        if (disposed || mapRef.current) return;

        const map = new mapsLib.Map(container, {
          center: KH_CENTER,
          zoom: 7,
          minZoom: 5,
          maxZoom: 17,
          restriction: {
            latLngBounds: MAX_BOUNDS,
            strictBounds: false,
          },
          gestureHandling: "cooperative",
          disableDefaultUI: true,
          zoomControl: true,
          zoomControlOptions: {
            position: google.maps.ControlPosition.RIGHT_BOTTOM,
          },
          clickableIcons: false,
          backgroundColor: cssColor("var(--map-bg)"),
          mapTypeId: BASEMAPS.light.mapTypeId,
          styles: BASEMAPS.light.styles,
        });

        const outlineRings = CAMBODIA_RINGS.map((ring) =>
          ring.map(([lng, lat]) => new google.maps.LatLng(lat, lng)),
        );

        const overlay = createBasinOverlay(mapsLib, container, outlineRings, {
          onHoverStation: (label, x, y) => setTooltip({ text: label, x, y }),
          onLeaveStation: () => setTooltip(null),
          onSelectStation: (stationId) => handlersRef.current.onSelectStation?.(stationId),
        });
        overlay.setMap(map);

        const setPointerCursor = (active: boolean) => {
          if (pointerActiveRef.current === active) return;
          pointerActiveRef.current = active;
          map.setOptions({ draggableCursor: active ? "pointer" : null });
        };

        listeners.push(
          map.addListener("idle", () => overlay.redraw()),
          map.addListener("bounds_changed", () => overlay.maybeRedrawOnDrift()),
          map.addListener("dragstart", () => setTooltip(null)),
          map.addListener("zoom_changed", () => setTooltip(null)),
          map.addListener("mouseout", () => {
            setPointerCursor(false);
            setTooltip(null);
          }),
          map.addListener("mousemove", (event: google.maps.MapMouseEvent) => {
            if (!event.latLng) {
              setPointerCursor(false);
              setTooltip(null);
              return;
            }
            const hit = overlay.hitTestElevated(event.latLng, 10);
            if (hit) {
              setPointerCursor(true);
              setTooltip({ text: hit.entry.tooltip, x: hit.x, y: hit.y });
            } else {
              setPointerCursor(false);
              setTooltip(null);
            }
          }),
          map.addListener("click", (event: google.maps.MapMouseEvent) => {
            if (!event.latLng) return;
            const hit = overlay.hitTestElevated(event.latLng, 12);
            if (hit) {
              handlersRef.current.onSelectCommune(hit.entry.row.commune_code);
            }
          }),
        );

        if (!fittedRef.current) {
          const bounds = new google.maps.LatLngBounds(
            { lat: COUNTRY_BOUNDS.minLat, lng: COUNTRY_BOUNDS.minLng },
            { lat: COUNTRY_BOUNDS.maxLat, lng: COUNTRY_BOUNDS.maxLng },
          );
          map.fitBounds(bounds, 24);
          google.maps.event.addListenerOnce(map, "idle", () => {
            if ((map.getZoom() ?? 0) > 8) {
              map.setZoom(8);
            }
          });
          fittedRef.current = true;
        }

        mapRef.current = map;
        overlayRef.current = overlay;
        setStatus("ready");
        setMapEpoch((epoch) => epoch + 1);
      } catch {
        if (!disposed) setStatus("error");
      }
    })();

    return () => {
      disposed = true;
      unsubscribeAuthFailure();
      listeners.forEach((listener) => listener.remove());
      overlayRef.current?.setMap(null);
      overlayRef.current = null;
      mapRef.current = null;
      fittedRef.current = false;
      pointerActiveRef.current = false;
      setTooltip(null);
    };
  }, [locale]);

  useEffect(() => {
    const map = mapRef.current;
    if (!mapEpoch || !map) return;
    const style = BASEMAPS[basemap];
    map.setOptions({
      mapTypeId: style.mapTypeId,
      styles: style.styles,
    });
  }, [mapEpoch, basemap]);

  useEffect(() => {
    const overlay = overlayRef.current;
    if (!mapEpoch || !overlay) return;

    const colors = new Map<string, string>();
    const colorOf = (value: string) => {
      const cached = colors.get(value);
      if (cached) return cached;
      const resolved = cssColor(value);
      colors.set(value, resolved);
      return resolved;
    };

    const normalPoints: google.maps.LatLng[] = [];
    const elevated: ElevatedEntry[] = [];

    positioned.forEach((row) => {
      const latLng = new google.maps.LatLng(row.lat, row.lng);
      if (row.tier === "NORMAL") {
        normalPoints.push(latLng);
        return;
      }

      const meta = TIER_META[row.tier];
      const lead =
        row.lead_time_hours != null ? `, ${t("floodArrival", { hours: row.lead_time_hours })}` : "";
      const forecast =
        row.forecast_tier != null
          ? `, ${
              row.forecast_lead_days != null
                ? tierT("forecastDays", {
                    days: row.forecast_lead_days,
                    tier: tierT(row.forecast_tier),
                  })
                : tierT("forecast", { tier: tierT(row.forecast_tier) })
            }`
          : "";

      elevated.push({
        row,
        latLng,
        color: colorOf(meta.color),
        severity: tierSeverity(row.tier),
        tooltip: `${row.commune_name_kh} (${row.commune_name_en}) — ${tierT(row.tier)}${lead}${forecast}`,
      });
    });

    const stationEntries: StationEntry[] = [];
    stations.forEach((station) => {
      const position =
        station.lat != null && station.lng != null
          ? { lat: station.lat, lng: station.lng }
          : STATION_POSITIONS[station.station_id];
      if (!position) return;
      const level = formatMeters(station.level_m);
      stationEntries.push({
        station,
        latLng: new google.maps.LatLng(position.lat, position.lng),
        selected: station.station_id === selectedStationId,
        label: t("stationTooltip", { name: station.name, level }),
      });
    });

    overlay.updateData({
      normalPoints,
      elevated,
      stations: stationEntries,
      normalColor: colorOf(TIER_META.NORMAL.color),
      outlineColor: colorOf("var(--navy)"),
      paperColor: colorOf("var(--paper)"),
    });
  }, [mapEpoch, positioned, stations, selectedStationId, t, tierT]);

  const clampedTooltipStyle = useMemo(() => {
    if (!tooltip) return undefined;
    const width = containerRef.current?.clientWidth ?? 0;
    const halfMax = 142;
    const clampedX =
      width > halfMax * 2
        ? Math.min(Math.max(tooltip.x, halfMax), width - halfMax)
        : tooltip.x;
    return {
      left: `${clampedX}px`,
      top: `${tooltip.y}px`,
    };
  }, [tooltip]);

  const unavailable = status === "missing-key" || status === "error";

  return (
    <div className="map-shell">
      <div className="basin-map-frame">
        <div
          ref={containerRef}
          className="basin-map-canvas"
          role="region"
          aria-label={t("aria", { count: positioned.length })}
        />
        {unavailable ? (
          <div className="basin-map-fallback" role="status">
            <p className="basin-map-fallback-card body-small">
              {status === "missing-key" ? t("missingApiKey") : t("loadError")}
            </p>
          </div>
        ) : (
          <div className="basemap-switcher" role="group" aria-label={t("basemapAria")}>
            {BASEMAP_ORDER.map((style) => (
              <button
                key={style}
                type="button"
                className="basemap-option label-small"
                aria-pressed={basemap === style}
                onClick={() => setBasemap(style)}
              >
                {t(BASEMAPS[style].labelKey)}
              </button>
            ))}
          </div>
        )}
        {tooltip && clampedTooltipStyle && (
          <div className="basin-tooltip" role="tooltip" style={clampedTooltipStyle}>
            {tooltip.text}
          </div>
        )}
      </div>
      <div className="map-legend label-small">
        {TIER_ORDER.map((tier) => (
          <span className="item" key={tier}>
            <span className="swatch" style={{ background: TIER_META[tier].color }} />
            {tierT(tier)}
          </span>
        ))}
        <span className="item">
          <span className="station-mark" aria-hidden="true" /> {t("stationLegend")}
        </span>
      </div>
    </div>
  );
}

const STATION_POSITIONS: Record<string, { lat: number; lng: number }> = {
  "014501": { lat: 13.5333, lng: 105.95 }, // Stung Treng
  "014901": { lat: 12.481, lng: 106.017 }, // Kratie
  "019802": { lat: 11.994647, lng: 105.46873 }, // Kompong Cham
  "019806": { lat: 11.2583, lng: 105.2833 }, // Neak Luong
  "020102": { lat: 11.81117, lng: 104.80678 }, // Prek Kdam
  "020106": { lat: 12.576, lng: 104.212 }, // Kampong Luong
  "033401": { lat: 11.563, lng: 104.9353 }, // Chaktomuk
  "033402": { lat: 11.242035, lng: 105.036156 }, // Koh Khel
};
