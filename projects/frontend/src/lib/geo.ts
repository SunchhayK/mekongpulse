// Pure geometry helpers for the basin map. No Leaflet, no DOM: these run in
// tests and in the browser alike.

export type LngLatRing = [number, number][];

/**
 * Ray-casting point-in-polygon against each ring's exterior.
 * A point inside any ring counts as inside. Rings shorter than 3 points are
 * degenerate and always test false.
 */
export function pointInRings(lat: number, lng: number, rings: LngLatRing[]): boolean {
  for (const ring of rings) {
    if (ring.length < 3) continue;
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [xi, yi] = ring[i];
      const [xj, yj] = ring[j];
      const straddles = yi > lat !== yj > lat;
      if (!straddles) continue;
      const intersectLng = ((xj - xi) * (lat - yi)) / (yj - yi) + xi;
      if (lng < intersectLng) inside = !inside;
    }
    if (inside) return true;
  }
  return false;
}

export interface RingsBBox {
  minLat: number;
  maxLat: number;
  minLng: number;
  maxLng: number;
}

/** Bounding box over every coordinate of every ring. */
export function ringsBBox(rings: LngLatRing[]): RingsBBox {
  let minLat = Infinity;
  let maxLat = -Infinity;
  let minLng = Infinity;
  let maxLng = -Infinity;
  for (const ring of rings) {
    for (const [lng, lat] of ring) {
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
      if (lng < minLng) minLng = lng;
      if (lng > maxLng) maxLng = lng;
    }
  }
  return { minLat, maxLat, minLng, maxLng };
}
