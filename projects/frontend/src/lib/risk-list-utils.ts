import type { CommuneRiskRow, FloodRiskTier } from "./api";
import { tierSeverity } from "./design";

export const DEFAULT_VISIBLE = 8;
export const PAGE_SIZE = 100;

export interface RiskListViewInput {
  rows: CommuneRiskRow[];
  province: string;
  tierFilter: FloodRiskTier | null;
  showAll: boolean;
  pageCount: number;
}

export interface RiskListView {
  provinceRows: CommuneRiskRow[];
  filtered: CommuneRiskRow[];
  visibleRows: CommuneRiskRow[];
  exportRows: CommuneRiskRow[];
  canToggleAll: boolean;
  hasMore: boolean;
  remainingCount: number;
}

export function computeRiskListView({
  rows,
  province,
  tierFilter,
  showAll,
  pageCount,
}: RiskListViewInput): RiskListView {
  const provinceRows =
    province === "ALL" ? rows : rows.filter((row) => row.province === province);

  let subset = provinceRows;
  if (tierFilter) {
    subset = subset.filter((row) => row.tier === tierFilter);
  } else if (!showAll) {
    const elevated = subset.filter(
      (row) => tierSeverity(row.tier) >= tierSeverity("ADVISORY"),
    );
    subset = elevated.length > 0 ? elevated : subset;
  }

  const filtered = [...subset].sort(
    (a, b) =>
      tierSeverity(b.tier) - tierSeverity(a.tier) ||
      b.score - a.score ||
      a.commune_name_en.localeCompare(b.commune_name_en),
  );

  const safePages = Math.max(1, Math.floor(pageCount));
  const limit = showAll || tierFilter ? safePages * PAGE_SIZE : DEFAULT_VISIBLE;
  const visibleRows = filtered.slice(0, limit);
  const remainingCount = Math.max(0, filtered.length - visibleRows.length);
  const hasMore = (showAll || Boolean(tierFilter)) && remainingCount > 0;

  // Toggle "Show all" only when unfiltered by tier and either the filtered list
  // has more rows than currently visible or non-elevated rows exist in the
  // active province scope (never comparing against total nationwide rows).
  const canToggleAll =
    !tierFilter &&
    (filtered.length > visibleRows.length ||
      (!showAll && provinceRows.length > filtered.length));

  return {
    provinceRows,
    filtered,
    visibleRows,
    exportRows: filtered,
    canToggleAll,
    hasMore,
    remainingCount,
  };
}

/**
 * Inline "Xd forecast: …" badge only for an elevated forecast, matching the
 * bulletin (bulletin.py): a NORMAL forecast beside a WARNING row reads as a contradiction.
 */
export function showForecastBadge(
  forecastTier: FloodRiskTier | null | undefined,
): forecastTier is Exclude<FloodRiskTier, "NORMAL"> {
  return forecastTier != null && forecastTier !== "NORMAL";
}
