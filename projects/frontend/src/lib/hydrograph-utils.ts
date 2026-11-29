export interface ChartPadding {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface ChartMetrics {
  width: number;
  height: number;
  padding: ChartPadding;
  fontSize: number;
  smallFontSize: number;
  isCompact: boolean;
}

export interface TimeSample {
  time: number;
}

export interface RoundRectContext {
  roundRect?: (x: number, y: number, w: number, h: number, radii?: number | number[]) => void;
  beginPath: () => void;
  moveTo: (x: number, y: number) => void;
  lineTo: (x: number, y: number) => void;
  quadraticCurveTo: (cpx: number, cpy: number, x: number, y: number) => void;
  closePath: () => void;
}

/**
 * Compute logical CSS canvas dimensions and typography metrics for the
 * container width so mobile viewports (~360px) render readable native-sized
 * labels rather than scaling down a 960px canvas.
 */
export function computeChartMetrics(containerWidth: number): ChartMetrics {
  const width = Math.max(280, Math.round(containerWidth > 0 ? containerWidth : 640));
  const isCompact = width < 520;
  const height = isCompact
    ? Math.round(Math.max(240, Math.min(300, width * 0.68)))
    : Math.round(Math.min(420, Math.max(300, width * 0.44)));

  return {
    width,
    height,
    padding: isCompact
      ? { left: 46, right: 42, top: 24, bottom: 32 }
      : { left: 64, right: 56, top: 24, bottom: 36 },
    fontSize: isCompact ? 11 : 12,
    smallFontSize: isCompact ? 10 : 11,
    isCompact,
  };
}

/**
 * Map a pointer/touch clientX coordinate onto the nearest sample index,
 * clamped to [0, samples.length - 1] when x < 0 or x > rectWidth.
 */
export function resolvePointerSampleIndex(
  samples: readonly TimeSample[],
  clientX: number,
  rectLeft: number,
  rectWidth: number,
  plotLeft: number,
  plotWidth: number,
  tMin: number,
  tMax: number,
  logicalWidth?: number,
): number {
  if (samples.length === 0) return -1;
  if (samples.length === 1 || rectWidth <= 0 || plotWidth <= 0) return 0;

  const localX = clientX - rectLeft;
  if (localX <= 0) return 0;
  if (localX >= rectWidth) return samples.length - 1;

  const targetWidth = logicalWidth ?? rectWidth;
  const canvasX = (localX / rectWidth) * targetWidth;

  if (canvasX <= plotLeft) return 0;
  if (canvasX >= plotLeft + plotWidth) return samples.length - 1;

  let best = 0;
  let bestDistance = Number.POSITIVE_INFINITY;
  for (let i = 0; i < samples.length; i += 1) {
    const x =
      plotLeft +
      (tMax === tMin ? plotWidth / 2 : ((samples[i].time - tMin) / (tMax - tMin)) * plotWidth);
    const distance = Math.abs(x - canvasX);
    if (distance < bestDistance) {
      bestDistance = distance;
      best = i;
    }
  }
  return best;
}

/**
 * Draw a rounded rectangle path, falling back to quadratic curves when
 * CanvasRenderingContext2D.roundRect is unavailable (older Android/iOS webviews).
 */
export function drawRoundRect(
  ctx: RoundRectContext,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
): void {
  const r = Math.max(0, Math.min(radius, width / 2, height / 2));
  ctx.beginPath();
  if (typeof ctx.roundRect === "function") {
    ctx.roundRect(x, y, width, height, r);
    return;
  }
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + width - r, y);
  ctx.quadraticCurveTo(x + width, y, x + width, y + r);
  ctx.lineTo(x + width, y + height - r);
  ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height);
  ctx.lineTo(x + r, y + height);
  ctx.quadraticCurveTo(x, y + height, x, y + height - r);
  ctx.lineTo(x, y + r);
  ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}
