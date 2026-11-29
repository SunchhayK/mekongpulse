"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { HydroForecastPoint } from "@/lib/api";
import { intlLocale } from "@/lib/design";
import {
  computeChartMetrics,
  drawRoundRect,
  resolvePointerSampleIndex,
} from "@/lib/hydrograph-utils";

export interface HydroObservation {
  timestamp: string; // ISO 8601
  waterLevelMeters: number;
  rainfallMm?: number;
  temperatureC?: number;
}

export interface HydrographChartProps {
  /** Station identifier (e.g. "020102") */
  stationId: string;
  /** Human-readable station name (e.g. "Prek Kdam") */
  stationName: string;
  /** Official alarm elevation threshold in meters */
  alarmStageMeters: number;
  /** Official flood crest elevation threshold in meters */
  floodStageMeters: number;
  /** 7-day time series observations */
  observations: HydroObservation[];
  /** Optional 7–14 day forecast points extending past "Now" */
  forecast?: HydroForecastPoint[];
}

interface ChartSample {
  kind: "observed" | "forecast";
  time: number;
  timestamp: string;
  level: number;
  levelLow?: number | null;
  levelHigh?: number | null;
  rainMm?: number | null;
  dischargeMedian?: number | null;
  confidenceScore?: number | null;
  leadDay?: number;
}

function cssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

export function HydrographChart({
  stationId,
  stationName,
  alarmStageMeters,
  floodStageMeters,
  observations,
  forecast,
}: HydrographChartProps) {
  const t = useTranslations("Hydrograph");
  const locale = useLocale();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState(640);
  const [hover, setHover] = useState<{
    index: number;
    x: number;
    y: number;
    align: "left" | "center" | "right";
  } | null>(null);

  useEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap) return;

    const updateWidth = () => {
      const nextWidth = Math.round(wrap.clientWidth);
      if (nextWidth > 0) {
        setContainerWidth((prev) => (prev === nextWidth ? prev : nextWidth));
      }
    };

    updateWidth();

    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", updateWidth);
      return () => window.removeEventListener("resize", updateWidth);
    }

    const observer = new ResizeObserver(updateWidth);
    observer.observe(wrap);
    return () => observer.disconnect();
  }, []);

  const metrics = useMemo(() => computeChartMetrics(containerWidth), [containerWidth]);

  const sorted = useMemo(
    () =>
      [...observations].sort(
        (a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime(),
      ),
    [observations],
  );

  const validForecast = useMemo(() => {
    if (!forecast || forecast.length === 0) return [];
    const lastObsTime =
      sorted.length > 0 ? new Date(sorted[sorted.length - 1].timestamp).getTime() : 0;
    return [...forecast]
      .filter((pt) => {
        if (pt.level_m == null) return false;
        const ms = new Date(pt.recorded_at).getTime();
        return !Number.isNaN(ms) && ms >= lastObsTime;
      })
      .sort((a, b) => new Date(a.recorded_at).getTime() - new Date(b.recorded_at).getTime());
  }, [forecast, sorted]);

  const samples: ChartSample[] = useMemo(() => {
    const obsSamples: ChartSample[] = sorted.map((p) => ({
      kind: "observed",
      time: new Date(p.timestamp).getTime(),
      timestamp: p.timestamp,
      level: p.waterLevelMeters,
      rainMm: p.rainfallMm ?? null,
    }));
    const fcSamples: ChartSample[] = validForecast.map((p) => ({
      kind: "forecast",
      time: new Date(p.recorded_at).getTime(),
      timestamp: p.recorded_at,
      level: p.level_m as number,
      levelLow: p.level_low_m ?? null,
      levelHigh: p.level_high_m ?? null,
      rainMm: p.rain_mm ?? null,
      dischargeMedian: p.discharge_median_m3s ?? null,
      confidenceScore: p.confidence_score ?? null,
      leadDay: p.lead_day,
    }));
    return [...obsSamples, ...fcSamples];
  }, [sorted, validForecast]);

  const hasForecast = validForecast.length > 0;
  const hasUncertaintyBand = useMemo(
    () => validForecast.some((p) => p.level_low_m != null && p.level_high_m != null),
    [validForecast],
  );

  const bounds = useMemo(() => {
    if (sorted.length < 2) {
      return { tMin: 0, tMax: 1, yMin: 0, yMax: 1 };
    }
    const obsTimes = sorted.map((p) => new Date(p.timestamp).getTime());
    const fcTimes = validForecast.map((p) => new Date(p.recorded_at).getTime());
    const tMin = obsTimes[0];
    const tMax = Math.max(
      obsTimes[obsTimes.length - 1],
      fcTimes.length ? fcTimes[fcTimes.length - 1] : obsTimes[obsTimes.length - 1],
    );
    const allLevels: number[] = sorted.map((p) => p.waterLevelMeters);
    validForecast.forEach((p) => {
      if (p.level_m != null) allLevels.push(p.level_m);
      if (p.level_low_m != null) allLevels.push(p.level_low_m);
      if (p.level_high_m != null) allLevels.push(p.level_high_m);
    });
    const yMin = Math.min(...allLevels, alarmStageMeters) - 0.4;
    const yMax = Math.max(...allLevels, floodStageMeters) + 0.4;
    return { tMin, tMax, yMin, yMax };
  }, [sorted, validForecast, alarmStageMeters, floodStageMeters]);

  const trendKey = useMemo(() => {
    if (sorted.length < 2) return "trendNoData" as const;
    const delta = sorted[sorted.length - 1].waterLevelMeters - sorted[0].waterLevelMeters;
    if (delta > 0.05) return "trendRising" as const;
    if (delta < -0.05) return "trendFalling" as const;
    return "trendSteady" as const;
  }, [sorted]);

  const alarmDashLabel = t("alarmLabel", { level: alarmStageMeters.toFixed(2) });
  const floodDashLabel = t("floodLabel", { level: floodStageMeters.toFixed(2) });
  const nowLabel = t("nowLabel");

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || sorted.length < 2) return;

    const { width, height, padding, fontSize, smallFontSize, isCompact } = metrics;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);

    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const primary = cssVar("--navy", "#213a63");
    const sky = cssVar("--sky", "#0ea5e9");
    const skyDeep = cssVar("--sky-deep", "#0369a1");
    const outlineVariant = cssVar("--line", "#e2e8f0");
    const onSurfaceVariant = cssVar("--slate", "#526079");
    const tertiary = cssVar("--tier-advisory", "#f59e0b");
    const error = cssVar("--tier-danger", "#dc2626");
    const surfaceLowest = cssVar("--map-bg", "#f7fafd");

    const plotW = width - padding.left - padding.right;
    const plotH = height - padding.top - padding.bottom;
    const { tMin, tMax, yMin, yMax } = bounds;
    const obsTimes = sorted.map((point) => new Date(point.timestamp).getTime());
    const nowTime = obsTimes[obsTimes.length - 1];

    const xOf = (time: number) =>
      padding.left + (tMax === tMin ? plotW / 2 : ((time - tMin) / (tMax - tMin)) * plotW);
    const yOf = (level: number) =>
      padding.top + plotH - ((level - yMin) / (yMax - yMin)) * plotH;

    // sunken plot canvas
    ctx.fillStyle = surfaceLowest;
    ctx.fillRect(padding.left, padding.top, plotW, plotH);

    // subtle sky-tinted forecast zone background
    const nowX = xOf(nowTime);
    if (hasForecast && nowX < padding.left + plotW) {
      ctx.fillStyle = "rgba(14, 165, 233, 0.05)";
      ctx.fillRect(nowX, padding.top, padding.left + plotW - nowX, plotH);
    }

    // horizontal grid + y labels
    ctx.font = `${fontSize}px 'IBM Plex Mono', ui-monospace, monospace`;
    ctx.fillStyle = onSurfaceVariant;
    ctx.strokeStyle = outlineVariant;
    ctx.lineWidth = 1;
    const ySteps = isCompact ? 4 : 5;
    for (let i = 0; i <= ySteps; i += 1) {
      const level = yMin + ((yMax - yMin) * i) / ySteps;
      const y = yOf(level);
      ctx.beginPath();
      ctx.moveTo(padding.left, y);
      ctx.lineTo(padding.left + plotW, y);
      ctx.stroke();
      ctx.textAlign = "right";
      ctx.textBaseline = "middle";
      ctx.fillText(level.toFixed(1), padding.left - 6, y);
    }

    // x labels (adaptive density so mobile ticks never collide)
    const spanDays = (tMax - tMin) / (24 * 3600 * 1000);
    const xSteps = isCompact ? (hasForecast ? 3 : 2) : hasForecast ? 5 : 4;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    for (let i = 0; i <= xSteps; i += 1) {
      const time = tMin + ((tMax - tMin) * i) / xSteps;
      const x = xOf(time);
      const label = new Intl.DateTimeFormat(intlLocale(locale), {
        timeZone: "Asia/Phnom_Penh",
        day: "2-digit",
        month: "short",
        ...(!isCompact && spanDays <= 8 ? { hour: "2-digit", minute: "2-digit", hour12: false } : {}),
      }).format(new Date(time));
      ctx.fillText(label, x, padding.top + plotH + 8);
    }

    // rainfall bars (observed + forecast on shared right-hand axis)
    const obsRainValues = sorted.map((p) => (p.rainfallMm != null && p.rainfallMm > 0 ? p.rainfallMm : 0));
    const fcRainValues = validForecast.map((p) => (p.rain_mm != null && p.rain_mm > 0 ? p.rain_mm : 0));
    const maxRain = Math.max(...obsRainValues, ...fcRainValues, 0);
    if (maxRain > 0) {
      const rainScaleMax = Math.max(10, Math.ceil(maxRain / 5) * 5);
      const rainBandH = plotH * 0.35;
      const obsBarWidth = Math.max(3, Math.min(12, (plotW / Math.max(sorted.length, 1)) * 0.65));
      ctx.fillStyle = sky;
      ctx.globalAlpha = 0.28;
      sorted.forEach((point, index) => {
        const mm = point.rainfallMm ?? 0;
        if (mm <= 0) return;
        const barH = Math.max(2, (mm / rainScaleMax) * rainBandH);
        const cx = xOf(obsTimes[index]);
        ctx.fillRect(cx - obsBarWidth / 2, padding.top + plotH - barH, obsBarWidth, barH);
      });

      if (validForecast.length > 0) {
        const fcBarWidth = Math.max(6, Math.min(16, plotW / Math.max(validForecast.length * 3, 6)));
        ctx.fillStyle = skyDeep;
        ctx.globalAlpha = 0.2;
        validForecast.forEach((point) => {
          const mm = point.rain_mm ?? 0;
          if (mm <= 0) return;
          const barH = Math.max(2, (mm / rainScaleMax) * rainBandH);
          const cx = xOf(new Date(point.recorded_at).getTime());
          ctx.fillRect(cx - fcBarWidth / 2, padding.top + plotH - barH, fcBarWidth, barH);
        });
      }
      ctx.globalAlpha = 1;

      // right-hand rainfall axis ticks
      ctx.fillStyle = sky;
      ctx.font = `${smallFontSize}px 'IBM Plex Mono', ui-monospace, monospace`;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(`${rainScaleMax}mm`, padding.left + plotW + 5, padding.top + plotH - rainBandH);
      ctx.fillText("0mm", padding.left + plotW + 5, padding.top + plotH);
      ctx.font = `${fontSize}px 'IBM Plex Mono', ui-monospace, monospace`;
    }

    // threshold dashed lines
    const dashLine = (level: number, color: string, label: string) => {
      const y = yOf(Math.min(level, yMax));
      ctx.strokeStyle = color;
      ctx.setLineDash([6, 6]);
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(padding.left, y);
      ctx.lineTo(padding.left + plotW, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = color;
      ctx.textAlign = "left";
      ctx.textBaseline = "bottom";
      ctx.fillText(label, padding.left + 6, y - 4);
    };
    dashLine(alarmStageMeters, tertiary, alarmDashLabel);
    dashLine(floodStageMeters, error, floodDashLabel);

    const lastObsY = yOf(sorted[sorted.length - 1].waterLevelMeters);

    // shaded P25–P75 uncertainty band in forecast zone (--sky at 14% alpha)
    if (hasForecast && hasUncertaintyBand) {
      ctx.fillStyle = "rgba(14, 165, 233, 0.14)";
      ctx.beginPath();
      ctx.moveTo(nowX, lastObsY);
      validForecast.forEach((pt) => {
        const x = xOf(new Date(pt.recorded_at).getTime());
        const high = pt.level_high_m ?? (pt.level_m as number);
        ctx.lineTo(x, yOf(high));
      });
      for (let i = validForecast.length - 1; i >= 0; i -= 1) {
        const pt = validForecast[i];
        const x = xOf(new Date(pt.recorded_at).getTime());
        const low = pt.level_low_m ?? (pt.level_m as number);
        ctx.lineTo(x, yOf(low));
      }
      ctx.closePath();
      ctx.fill();
    }

    // observed water level trajectory
    ctx.strokeStyle = primary;
    ctx.lineWidth = 2.5;
    ctx.lineJoin = "round";
    ctx.beginPath();
    sorted.forEach((point, index) => {
      const x = xOf(obsTimes[index]);
      const y = yOf(point.waterLevelMeters);
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // fill under observed curve, flat low-opacity primary
    ctx.globalAlpha = 0.08;
    ctx.fillStyle = primary;
    ctx.beginPath();
    ctx.moveTo(xOf(obsTimes[0]), yOf(yMin));
    sorted.forEach((point, index) => ctx.lineTo(xOf(obsTimes[index]), yOf(point.waterLevelMeters)));
    ctx.lineTo(nowX, yOf(yMin));
    ctx.closePath();
    ctx.fill();
    ctx.globalAlpha = 1;

    // forecast dashed curve + "Now" vertical divider
    if (hasForecast) {
      // dashed forecast curve connecting smoothly from last observed point
      ctx.strokeStyle = skyDeep;
      ctx.lineWidth = 2.5;
      ctx.lineJoin = "round";
      ctx.setLineDash([6, 4]);
      ctx.beginPath();
      ctx.moveTo(nowX, lastObsY);
      validForecast.forEach((pt) => {
        const x = xOf(new Date(pt.recorded_at).getTime());
        const y = yOf(pt.level_m as number);
        ctx.lineTo(x, y);
      });
      ctx.stroke();
      ctx.setLineDash([]);

      // subtle markers on forecast points
      validForecast.forEach((pt) => {
        const x = xOf(new Date(pt.recorded_at).getTime());
        const y = yOf(pt.level_m as number);
        ctx.fillStyle = "#ffffff";
        ctx.beginPath();
        ctx.arc(x, y, 3.2, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = skyDeep;
        ctx.lineWidth = 1.8;
        ctx.stroke();
      });

      // crisp vertical dashed "Now" divider
      ctx.strokeStyle = skyDeep;
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(nowX, padding.top);
      ctx.lineTo(nowX, padding.top + plotH);
      ctx.stroke();
      ctx.setLineDash([]);

      // "Now" label pill at top of divider (safe on older webviews without ctx.roundRect)
      ctx.font = `600 ${smallFontSize}px 'IBM Plex Sans', sans-serif`;
      const labelW = ctx.measureText(nowLabel).width + 12;
      const pillX = Math.max(
        padding.left + 2,
        Math.min(nowX - labelW / 2, padding.left + plotW - labelW - 2),
      );
      const pillY = padding.top - 16;
      ctx.fillStyle = skyDeep;
      drawRoundRect(ctx, pillX, pillY, labelW, 18, 9);
      ctx.fill();
      ctx.fillStyle = "#ffffff";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(nowLabel, pillX + labelW / 2, pillY + 9);
    }

    // last observed point marker
    ctx.fillStyle = primary;
    ctx.beginPath();
    ctx.arc(nowX, lastObsY, 4, 0, Math.PI * 2);
    ctx.fill();

    // unified hover crosshair
    if (hover) {
      const sample = samples[hover.index];
      if (sample) {
        const x = xOf(sample.time);
        const y = yOf(sample.level);
        ctx.strokeStyle = sample.kind === "forecast" ? sky : outlineVariant;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x, padding.top);
        ctx.lineTo(x, padding.top + plotH);
        ctx.stroke();
        ctx.strokeStyle = sample.kind === "forecast" ? skyDeep : primary;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(x, y, 5, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
  }, [
    metrics,
    sorted,
    validForecast,
    samples,
    bounds,
    hasForecast,
    hasUncertaintyBand,
    alarmStageMeters,
    floodStageMeters,
    hover,
    locale,
    alarmDashLabel,
    floodDashLabel,
    nowLabel,
  ]);

  const current = sorted.length ? sorted[sorted.length - 1].waterLevelMeters : null;

  function updateHoverFromClientX(clientX: number) {
    const canvas = canvasRef.current;
    if (!canvas || samples.length < 2) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const { width, height, padding } = metrics;
    const plotW = width - padding.left - padding.right;
    const plotH = height - padding.top - padding.bottom;
    const { tMin, tMax, yMin, yMax } = bounds;

    const best = resolvePointerSampleIndex(
      samples,
      clientX,
      rect.left,
      rect.width,
      padding.left,
      plotW,
      tMin,
      tMax,
      width,
    );
    if (best < 0) return;

    const sample = samples[best];
    const xCanvas =
      padding.left + (tMax === tMin ? plotW / 2 : ((sample.time - tMin) / (tMax - tMin)) * plotW);
    const yCanvas = padding.top + plotH - ((sample.level - yMin) / (yMax - yMin)) * plotH;
    const xPx = xCanvas * (rect.width / width);
    const ratio = xPx / rect.width;
    const align: "left" | "center" | "right" =
      ratio < 0.22 ? "left" : ratio > 0.78 ? "right" : "center";

    setHover({
      index: best,
      x: xPx,
      y: yCanvas * (rect.height / height),
      align,
    });
  }

  if (sorted.length < 2) {
    return (
      <div className="empty-state body-medium" data-empty="true">
        {t("empty")}
      </div>
    );
  }

  const hoverSample = hover ? samples[hover.index] : null;

  return (
    <div className="hydrograph-canvas-wrap" ref={wrapRef}>
      <canvas
        ref={canvasRef}
        style={{ width: "100%", height: `${metrics.height}px`, touchAction: "pan-y" }}
        role="img"
        aria-label={t("canvasAria", {
          station: stationName,
          id: stationId,
          current: current?.toFixed(2) ?? "",
          trend: t(trendKey),
          alarm: alarmStageMeters.toFixed(2),
          flood: floodStageMeters.toFixed(2),
        })}
        onPointerDown={(event) => updateHoverFromClientX(event.clientX)}
        onPointerMove={(event) => {
          if (event.pointerType === "mouse" || event.buttons > 0) {
            updateHoverFromClientX(event.clientX);
          }
        }}
        onPointerLeave={(event) => {
          if (event.pointerType === "mouse") setHover(null);
        }}
        onPointerCancel={() => setHover(null)}
        onTouchStart={(event) => {
          const touch = event.touches[0];
          if (touch) updateHoverFromClientX(touch.clientX);
        }}
        onTouchMove={(event) => {
          const touch = event.touches[0];
          if (touch) updateHoverFromClientX(touch.clientX);
        }}
      />
      {hoverSample && hover && (
        <div
          className="hydrograph-tooltip label-small"
          data-kind={hoverSample.kind}
          data-align={hover.align}
          style={{ left: hover.x, top: hover.y }}
        >
          <span className="hydrograph-tooltip-kind">
            {hoverSample.kind === "forecast"
              ? hoverSample.leadDay != null
                ? t("forecastDay", { day: hoverSample.leadDay })
                : t("forecast")
              : t("observed")}
          </span>
          {" · "}
          {hoverSample.level.toFixed(2)} m
          {hoverSample.kind === "forecast" &&
          hoverSample.levelLow != null &&
          hoverSample.levelHigh != null
            ? ` (${t("rangeValue", {
                low: hoverSample.levelLow.toFixed(2),
                high: hoverSample.levelHigh.toFixed(2),
              })})`
            : ""}
          {hoverSample.kind === "forecast" && hoverSample.dischargeMedian != null
            ? ` · ${t("dischargeValue", { value: Math.round(hoverSample.dischargeMedian) })}`
            : ""}
          {hoverSample.rainMm != null && hoverSample.rainMm > 0
            ? ` · ${hoverSample.rainMm.toFixed(1)} mm`
            : ""}
          {hoverSample.kind === "forecast" && hoverSample.confidenceScore != null
            ? ` · ${t("confidenceValue", { score: Math.round(hoverSample.confidenceScore) })}`
            : ""}
          {" · "}
          {new Date(hoverSample.timestamp).toLocaleString(intlLocale(locale), {
            timeZone: "Asia/Phnom_Penh",
            day: "2-digit",
            month: "short",
            ...(hoverSample.kind === "observed"
              ? { hour: "2-digit", minute: "2-digit", hour12: false }
              : {}),
          })}
        </div>
      )}
      {hasForecast && (
        <div className="hydrograph-legend label-small muted" aria-hidden="true">
          <span className="hydrograph-legend-item">
            <span className="hydrograph-swatch hydrograph-swatch--observed" />
            {t("observed")}
          </span>
          <span className="hydrograph-legend-item">
            <span className="hydrograph-swatch hydrograph-swatch--forecast" />
            {t("forecast")}
          </span>
          {hasUncertaintyBand && (
            <span className="hydrograph-legend-item">
              <span className="hydrograph-swatch hydrograph-swatch--band" />
              {t("uncertaintyBand")}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
