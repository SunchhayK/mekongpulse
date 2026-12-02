"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { CommuneRiskRow, FloodRiskTier, StationTelemetry } from "@/lib/api";
import {
  clusterElevatedPoints,
  COMMUNE_HIT_RADIUS_PX,
  filterCommunesByTier,
  hitTestCandidates,
  type HitCandidate,
  type ProjectedPoint,
} from "@/lib/basin-map-utils";
import cambodiaOutline from "@/lib/cambodia-outline.json";
import {
  formatMeters,
  formatNumber,
  KH_BBOX,
  TIER_META,
  TIER_ORDER,
  tierSeverity,
} from "@/lib/design";
import { pointInRings, ringsBBox, type LngLatRing } from "@/lib/geo";
import {
  getGoogleMapsApiKey,
  LIGHT_RIVER_LAB_STYLES,
  loadGoogleMaps,
  subscribeGoogleMapsAuthFailure,
} from "@/lib/google-maps";
import {
  REPLAY_EVIDENCE_URL,
  type ReplayStationPoint,
  type ReplayVerificationCounts,
  type ReplayVerificationOutcome,
} from "@/lib/replay-utils";
import "./basin-map.css";

export interface ReplayOverlayMeta {
  sarFloodedCodes: Set<string>;
  outcomes: Map<string, ReplayVerificationOutcome>;
  counts: ReplayVerificationCounts;
  stations: ReplayStationPoint[];
}

export interface BasinMapProps {
  communes: CommuneRiskRow[];
  stations: StationTelemetry[];
  tierFilter?: FloodRiskTier | null;
  selectedStationId?: string;
  onSelectCommune: (communeCode: string) => void;
  onSelectStation?: (stationId: string) => void;
  replay?: ReplayOverlayMeta | null;
}

type BasemapStyle = "light" | "streets" | "terrain";
type MapStatus = "loading" | "ready" | "missing-key" | "error";
type PositionedCommune = CommuneRiskRow & { lat: number; lng: number };

interface TooltipState {
  text: string;
  x: number;
  y: number;
}

interface CommuneEntry {
  row: PositionedCommune;
  latLng: google.maps.LatLng;
  color: string;
  severity: number;
  tooltip: string;
  sarFlooded: boolean;
}

interface StationEntry {
  stationId: string;
  latLng: google.maps.LatLng;
  selected: boolean;
  label: string;
}

type HitPayload =
  | {
      type: "commune";
      entry: CommuneEntry;
    }
  | {
      type: "cluster";
      count: number;
      latLng: google.maps.LatLng;
      tooltip: string;
    };

interface OverlayData {
  normal: CommuneEntry[];
  elevated: CommuneEntry[];
  stations: StationEntry[];
  emphasizeNormal: boolean;
  normalColor: string;
  outlineColor: string;
  paperColor: string;
  sarRingColor: string;
  formatClusterTooltip: (count: number) => string;
}

interface BasinOverlayHandle {
  setMap: (map: google.maps.Map | null) => void;
  updateData: (next: OverlayData) => void;
  redraw: () => void;
  maybeRedrawOnDrift: () => void;
  hitTest: (
    latLng: google.maps.LatLng,
    maxDistancePx?: number,
  ) => { payload: HitPayload; x: number; y: number } | null;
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
    private projectedCandidates: HitCandidate<HitPayload>[] = [];
    private lastCenterDiv: { x: number; y: number } | null = null;
    private data: OverlayData = {
      normal: [],
      elevated: [],
      stations: [],
      emphasizeNormal: false,
      normalColor: "#64748b",
      outlineColor: "#213a63",
      paperColor: "#ffffff",
      sarRingColor: "#0369a1",
      formatClusterTooltip: (count) => `${count}`,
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
      this.projectedCandidates = [];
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

    hitTest(
      latLng: google.maps.LatLng,
      maxDistancePx = COMMUNE_HIT_RADIUS_PX,
    ): { payload: HitPayload; x: number; y: number } | null {
      const projection = this.getProjection();
      if (!projection || this.projectedCandidates.length === 0) return null;
      const cursor = projection.fromLatLngToDivPixel(latLng);
      if (!cursor) return null;

      const hit = hitTestCandidates(
        this.projectedCandidates,
        cursor.x,
        cursor.y,
        maxDistancePx,
      );
      if (!hit) return null;

      const targetLatLng =
        hit.candidate.payload.type === "cluster"
          ? hit.candidate.payload.latLng
          : hit.candidate.payload.entry.latLng;
      const containerPt = projection.fromLatLngToContainerPixel(targetLatLng);
      if (!containerPt) return null;
      return { payload: hit.candidate.payload, x: containerPt.x, y: containerPt.y };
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
        button.addEventListener("click", () => callbacks.onSelectStation(entry.stationId));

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

      const candidates: HitCandidate<HitPayload>[] = [];

      // 1. NORMAL communes (tappable dots)
      if (this.data.normal.length > 0) {
        const radius = this.data.emphasizeNormal ? 4.2 : 3;
        const sarNormalPts: Array<{ x: number; y: number }> = [];
        ctx.save();
        ctx.globalAlpha = this.data.emphasizeNormal ? 0.85 : 0.42;
        ctx.fillStyle = this.data.normalColor;
        ctx.beginPath();
        for (const entry of this.data.normal) {
          const pt = projection.fromLatLngToDivPixel(entry.latLng);
          if (!pt) continue;
          candidates.push({
            kind: "normal",
            x: pt.x,
            y: pt.y,
            severity: 0,
            payload: { type: "commune", entry },
          });
          const x = pt.x - canvasLeft;
          const y = pt.y - canvasTop;
          if (x < -8 || x > canvasW + 8 || y < -8 || y > canvasH + 8) continue;
          ctx.moveTo(x + radius, y);
          ctx.arc(x, y, radius, 0, Math.PI * 2);
          if (entry.sarFlooded) {
            sarNormalPts.push({ x, y });
          }
        }
        ctx.fill();
        if (sarNormalPts.length > 0) {
          const ringRadius = radius + 2.4;
          ctx.globalAlpha = 0.9;
          ctx.strokeStyle = this.data.sarRingColor;
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          for (const pt of sarNormalPts) {
            ctx.moveTo(pt.x + ringRadius, pt.y);
            ctx.arc(pt.x, pt.y, ringRadius, 0, Math.PI * 2);
          }
          ctx.stroke();
        }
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

      // 3. Elevated communes (clustered at zoom <= 8, individual dots above)
      if (this.data.elevated.length > 0) {
        const projectedElevated: ProjectedPoint<CommuneEntry>[] = [];
        for (const entry of this.data.elevated) {
          const pt = projection.fromLatLngToDivPixel(entry.latLng);
          if (!pt) continue;
          projectedElevated.push({
            item: entry,
            x: pt.x,
            y: pt.y,
            severity: entry.severity,
          });
        }

        const zoom = map.getZoom() ?? 7;
        const clusters = clusterElevatedPoints(projectedElevated, zoom);

        ctx.save();
        ctx.globalAlpha = 1;
        for (const cluster of clusters) {
          const x = cluster.x - canvasLeft;
          const y = cluster.y - canvasTop;
          const onCanvas = x >= -24 && x <= canvasW + 24 && y >= -24 && y <= canvasH + 24;

          if (cluster.count === 1) {
            const entry = cluster.representative;
            candidates.push({
              kind: "elevated",
              x: cluster.x,
              y: cluster.y,
              severity: entry.severity,
              payload: { type: "commune", entry },
            });
            if (!onCanvas) continue;
            ctx.beginPath();
            ctx.arc(x, y, 5.5, 0, Math.PI * 2);
            ctx.fillStyle = entry.color;
            ctx.fill();
            ctx.lineWidth = 1.5;
            ctx.strokeStyle = this.data.paperColor;
            ctx.stroke();
            if (entry.sarFlooded) {
              ctx.beginPath();
              ctx.arc(x, y, 8.2, 0, Math.PI * 2);
              ctx.lineWidth = 2;
              ctx.strokeStyle = this.data.sarRingColor;
              ctx.stroke();
            }
          } else {
            const avgLat =
              cluster.items.reduce((sum, item) => sum + item.row.lat, 0) / cluster.items.length;
            const avgLng =
              cluster.items.reduce((sum, item) => sum + item.row.lng, 0) / cluster.items.length;
            const clusterLatLng = new google.maps.LatLng(avgLat, avgLng);
            const hasSar = cluster.items.some((item) => item.sarFlooded);
            candidates.push({
              kind: "cluster",
              x: cluster.x,
              y: cluster.y,
              severity: cluster.maxSeverity,
              payload: {
                type: "cluster",
                count: cluster.count,
                latLng: clusterLatLng,
                tooltip: this.data.formatClusterTooltip(cluster.count),
              },
            });
            if (!onCanvas) continue;
            const badgeRadius = cluster.count >= 100 ? 15 : cluster.count >= 10 ? 13 : 11;
            if (hasSar) {
              ctx.beginPath();
              ctx.arc(x, y, badgeRadius + 3.2, 0, Math.PI * 2);
              ctx.lineWidth = 2;
              ctx.strokeStyle = this.data.sarRingColor;
              ctx.stroke();
            }
            ctx.beginPath();
            ctx.arc(x, y, badgeRadius, 0, Math.PI * 2);
            ctx.fillStyle = cluster.representative.color;
            ctx.fill();
            ctx.lineWidth = 2;
            ctx.strokeStyle = this.data.paperColor;
            ctx.stroke();

            ctx.fillStyle = "#ffffff";
            ctx.font = "700 11px 'IBM Plex Mono', ui-monospace, monospace";
            ctx.textAlign = "center";
            ctx.textBaseline = "middle";
            ctx.fillText(String(cluster.count), x, y + 0.5);
          }
        }
        ctx.restore();
      }

      this.projectedCandidates = candidates;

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
  tierFilter = null,
  selectedStationId,
  onSelectCommune,
  onSelectStation,
  replay = null,
}: BasinMapProps) {
  const t = useTranslations("Map");
  const tierT = useTranslations("Tier");
  const replayT = useTranslations("Replay");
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

  const positioned = useMemo(() => {
    const insideCambodia = communes.filter(
      (row): row is PositionedCommune =>
        row.lat != null && row.lng != null && pointInRings(row.lat, row.lng, CAMBODIA_RINGS),
    );
    return filterCommunesByTier(insideCambodia, tierFilter);
  }, [communes, tierFilter]);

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
            const hit = overlay.hitTest(event.latLng, COMMUNE_HIT_RADIUS_PX);
            if (hit) {
              setPointerCursor(true);
              const text =
                hit.payload.type === "cluster"
                  ? hit.payload.tooltip
                  : hit.payload.entry.tooltip;
              setTooltip({ text, x: hit.x, y: hit.y });
            } else {
              setPointerCursor(false);
              setTooltip(null);
            }
          }),
          map.addListener("click", (event: google.maps.MapMouseEvent) => {
            if (!event.latLng) return;
            const hit = overlay.hitTest(event.latLng, COMMUNE_HIT_RADIUS_PX);
            if (!hit) return;
            if (hit.payload.type === "cluster") {
              setTooltip(null);
              map.panTo(hit.payload.latLng);
              map.setZoom(Math.min((map.getZoom() ?? 7) + 2, 11));
              return;
            }
            handlersRef.current.onSelectCommune(hit.payload.entry.row.commune_code);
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

    const normal: CommuneEntry[] = [];
    const elevated: CommuneEntry[] = [];

    positioned.forEach((row) => {
      const latLng = new google.maps.LatLng(row.lat, row.lng);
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
      const sarFlooded = Boolean(replay?.sarFloodedCodes.has(row.commune_code));
      const outcome = replay?.outcomes.get(row.commune_code);
      const replaySuffix = replay
        ? [
            sarFlooded ? t("sarTooltipFlag") : null,
            outcome === "hit"
              ? replayT("outcomeHit")
              : outcome === "missed"
                ? replayT("outcomeMissed")
                : outcome === "false_alarm"
                  ? replayT("outcomeFalseAlarm")
                  : null,
          ]
            .filter(Boolean)
            .join(" · ")
        : "";

      const entry: CommuneEntry = {
        row,
        latLng,
        color: colorOf(meta.color),
        severity: tierSeverity(row.tier),
        tooltip: `${row.commune_name_kh} (${row.commune_name_en}) — ${tierT(row.tier)}${lead}${forecast}${replaySuffix ? ` · ${replaySuffix}` : ""}`,
        sarFlooded,
      };

      if (row.tier === "NORMAL") {
        normal.push(entry);
      } else {
        elevated.push(entry);
      }
    });

    const stationEntries: StationEntry[] = [];
    if (replay) {
      replay.stations.forEach((station) => {
        const statusLabel =
          station.status === "above_alarm"
            ? t("stationStatusAbove")
            : station.status === "near_alarm"
              ? t("stationStatusNear")
              : t("stationStatusBelow");
        const label =
          station.pct_of_alarm != null
            ? t("stationReplayTooltip", {
                name: station.name,
                pct: station.pct_of_alarm.toFixed(1),
                status: statusLabel,
              })
            : t("stationReplayNoData", { name: station.name });
        stationEntries.push({
          stationId: station.station_id,
          latLng: new google.maps.LatLng(station.lat, station.lng),
          selected: station.status === "above_alarm",
          label,
        });
      });
    } else {
      stations.forEach((station) => {
        const position =
          station.lat != null && station.lng != null
            ? { lat: station.lat, lng: station.lng }
            : STATION_POSITIONS[station.station_id];
        if (!position) return;
        const level = formatMeters(station.level_m);
        stationEntries.push({
          stationId: station.station_id,
          latLng: new google.maps.LatLng(position.lat, position.lng),
          selected: station.station_id === selectedStationId,
          label: t("stationTooltip", { name: station.name, level }),
        });
      });
    }

    overlay.updateData({
      normal,
      elevated,
      stations: stationEntries,
      emphasizeNormal: tierFilter === "NORMAL",
      normalColor: colorOf(TIER_META.NORMAL.color),
      outlineColor: colorOf("var(--navy)"),
      paperColor: colorOf("var(--paper)"),
      sarRingColor: colorOf("var(--sky-deep)"),
      formatClusterTooltip: (count) => t("clusterTooltip", { count }),
    });
  }, [mapEpoch, positioned, stations, selectedStationId, tierFilter, replay, t, tierT, replayT]);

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
        {replay && (
          <span className="item">
            <span className="sar-ring-swatch" aria-hidden="true" /> {t("sarFloodedLegend")}
          </span>
        )}
      </div>
      {replay && (
        <div
          className="replay-verification-bar"
          aria-label={replayT("verificationAria")}
        >
          <div className="replay-verification-metrics label-small">
            <span className="replay-metric replay-metric--hit">
              <span className="replay-metric-dot" aria-hidden="true" />
              <span>{replayT("outcomeHit")}</span>
              <strong className="replay-metric-count">
                {formatNumber(replay.counts.hits, locale)}
              </strong>
            </span>
            <span className="replay-metric replay-metric--missed">
              <span className="replay-metric-dot" aria-hidden="true" />
              <span>{replayT("outcomeMissed")}</span>
              <strong className="replay-metric-count">
                {formatNumber(replay.counts.missed, locale)}
              </strong>
            </span>
            <span className="replay-metric replay-metric--false">
              <span className="replay-metric-dot" aria-hidden="true" />
              <span>{replayT("outcomeFalseAlarm")}</span>
              <strong className="replay-metric-count">
                {formatNumber(replay.counts.falseAlarms, locale)}
              </strong>
            </span>
            <span className="replay-metric replay-metric--sar">
              <span className="sar-ring-swatch" aria-hidden="true" />
              <span>{replayT("sarFloodedCount")}</span>
              <strong className="replay-metric-count">
                {formatNumber(replay.counts.sarFloodedByDay, locale)}
              </strong>
            </span>
          </div>
          <p className="replay-scope-caption body-small">
            {replayT("scopeCaption")}
            <a
              href={REPLAY_EVIDENCE_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="replay-evidence-link"
            >
              {replayT("evidenceLink")}
            </a>
          </p>
        </div>
      )}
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
