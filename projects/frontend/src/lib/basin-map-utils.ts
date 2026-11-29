import type { FloodRiskTier } from "./api";

/** Minimum touch hit radius in CSS pixels (22 px radius = 44 px touch diameter). */
export const COMMUNE_HIT_RADIUS_PX = 22;

/** Maximum Google Maps zoom level at which nearby elevated communes are clustered. */
export const CLUSTER_MAX_ZOOM = 8;

/** Screen-space clustering radius in CSS pixels at low zoom. */
export const CLUSTER_RADIUS_PX = 26;

export interface ProjectedPoint<T> {
  item: T;
  x: number;
  y: number;
  severity: number;
}

export interface MapCluster<T> {
  id: string;
  x: number;
  y: number;
  count: number;
  maxSeverity: number;
  items: T[];
  representative: T;
}

export interface HitCandidate<T> {
  kind: "cluster" | "elevated" | "normal";
  x: number;
  y: number;
  severity: number;
  payload: T;
}

export function filterCommunesByTier<T extends { tier: FloodRiskTier }>(
  communes: readonly T[],
  tierFilter?: FloodRiskTier | null,
): T[] {
  if (!tierFilter) return [...communes];
  return communes.filter((row) => row.tier === tierFilter);
}

export function clusterElevatedPoints<T>(
  points: readonly ProjectedPoint<T>[],
  zoom: number,
  options?: { maxZoom?: number; radiusPx?: number },
): MapCluster<T>[] {
  const maxZoom = options?.maxZoom ?? CLUSTER_MAX_ZOOM;
  const radiusPx = options?.radiusPx ?? CLUSTER_RADIUS_PX;

  if (points.length === 0) return [];

  if (zoom > maxZoom) {
    return points.map((pt, idx) => ({
      id: `pt-${idx}`,
      x: pt.x,
      y: pt.y,
      count: 1,
      maxSeverity: pt.severity,
      items: [pt.item],
      representative: pt.item,
    }));
  }

  // Highest-severity communes seed clusters first so each cluster's
  // representative and badge color reflect the worst risk inside it.
  const ordered = [...points].sort(
    (a, b) => b.severity - a.severity || a.x - b.x || a.y - b.y,
  );
  const radiusSq = radiusPx * radiusPx;

  interface MutableCluster {
    sumX: number;
    sumY: number;
    x: number;
    y: number;
    maxSeverity: number;
    items: T[];
    representative: T;
  }

  const clusters: MutableCluster[] = [];

  for (const pt of ordered) {
    let best: MutableCluster | null = null;
    let bestDistSq = Number.POSITIVE_INFINITY;

    for (const cluster of clusters) {
      const dx = pt.x - cluster.x;
      const dy = pt.y - cluster.y;
      const distSq = dx * dx + dy * dy;
      if (distSq <= radiusSq && distSq < bestDistSq) {
        best = cluster;
        bestDistSq = distSq;
      }
    }

    if (best) {
      best.items.push(pt.item);
      best.sumX += pt.x;
      best.sumY += pt.y;
      best.x = best.sumX / best.items.length;
      best.y = best.sumY / best.items.length;
      if (pt.severity > best.maxSeverity) {
        best.maxSeverity = pt.severity;
        best.representative = pt.item;
      }
    } else {
      clusters.push({
        sumX: pt.x,
        sumY: pt.y,
        x: pt.x,
        y: pt.y,
        maxSeverity: pt.severity,
        items: [pt.item],
        representative: pt.item,
      });
    }
  }

  return clusters.map((cluster, idx) => ({
    id: `cl-${idx}`,
    x: cluster.x,
    y: cluster.y,
    count: cluster.items.length,
    maxSeverity: cluster.maxSeverity,
    items: cluster.items,
    representative: cluster.representative,
  }));
}

export function hitTestCandidates<T>(
  candidates: readonly HitCandidate<T>[],
  cursorX: number,
  cursorY: number,
  maxDistancePx = COMMUNE_HIT_RADIUS_PX,
): { candidate: HitCandidate<T>; distSq: number } | null {
  if (candidates.length === 0) return null;
  const maxDistSq = maxDistancePx * maxDistancePx;

  let bestElevated: { candidate: HitCandidate<T>; distSq: number } | null = null;
  let bestNormal: { candidate: HitCandidate<T>; distSq: number } | null = null;

  for (const candidate of candidates) {
    const dx = candidate.x - cursorX;
    const dy = candidate.y - cursorY;
    const distSq = dx * dx + dy * dy;
    if (distSq > maxDistSq) continue;

    if (candidate.kind === "normal") {
      if (!bestNormal || distSq < bestNormal.distSq) {
        bestNormal = { candidate, distSq };
      }
    } else if (
      !bestElevated ||
      candidate.severity > bestElevated.candidate.severity ||
      (candidate.severity === bestElevated.candidate.severity && distSq < bestElevated.distSq)
    ) {
      bestElevated = { candidate, distSq };
    }
  }

  return bestElevated ?? bestNormal;
}
