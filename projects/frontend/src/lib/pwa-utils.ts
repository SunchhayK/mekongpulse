import type { CommuneRiskRow, SearchHit } from "./api";

export type SatelliteBasemapId = "hybrid" | "satellite" | "terrain" | "light";

export interface NetworkInformationLike {
  saveData?: boolean;
  effectiveType?: string;
}

export interface NavigatorWithConnection {
  connection?: NetworkInformationLike;
}

/** Returns true when the browser/OS signals reduced-data preference (Save-Data). */
export function isSaveDataEnabled(nav?: NavigatorWithConnection): boolean {
  const target =
    nav ??
    (typeof navigator !== "undefined" ? (navigator as NavigatorWithConnection) : undefined);
  return Boolean(target?.connection?.saveData);
}

/**
 * Selects the default commune map basemap: lightweight vector roadmap when
 * Save-Data is active on rural 3G connections, hybrid satellite otherwise.
 */
export function defaultBasemap(saveData?: boolean): SatelliteBasemapId {
  const shouldSave = saveData !== undefined ? saveData : isSaveDataEnabled();
  return shouldSave ? "light" : "hybrid";
}

/**
 * Offline fallback commune search against cached dashboard `riskRows`.
 * Matches Khmer name, English name, province, or commune code and ranks
 * direct prefix matches first.
 */
export function searchCommunesLocally(
  rows: readonly CommuneRiskRow[],
  query: string,
  limit = 10,
): SearchHit[] {
  const needle = query.trim().toLowerCase();
  if (!needle || rows.length === 0 || limit <= 0) return [];

  const scored: Array<{ rank: number; row: CommuneRiskRow }> = [];
  for (const row of rows) {
    const en = row.commune_name_en.toLowerCase();
    const kh = row.commune_name_kh.toLowerCase();
    const prov = (row.province ?? "").toLowerCase();
    const code = row.commune_code.toLowerCase();

    let rank: number | null = null;
    if (en.startsWith(needle) || kh.startsWith(needle) || code.startsWith(needle)) {
      rank = 0;
    } else if (en.includes(needle) || kh.includes(needle) || code.includes(needle)) {
      rank = 1;
    } else if (prov.includes(needle)) {
      rank = 2;
    }

    if (rank !== null) {
      scored.push({ rank, row });
    }
  }

  scored.sort(
    (a, b) =>
      a.rank - b.rank ||
      a.row.commune_name_en.localeCompare(b.row.commune_name_en),
  );

  return scored.slice(0, limit).map(({ row }) => ({
    commune_code: row.commune_code,
    name_kh: row.commune_name_kh,
    name_en: row.commune_name_en,
    district_en: null,
    province_en: row.province,
    lat: row.lat,
    lng: row.lng,
    has_boundary: false,
  }));
}
