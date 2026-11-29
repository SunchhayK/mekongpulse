import { describe, expect, test } from "bun:test";
import type { CommuneRiskRow, FloodRiskTier } from "../api";
import { computeRiskListView, DEFAULT_VISIBLE, PAGE_SIZE } from "../risk-list-utils";

function makeCommunes(
  count: number,
  province: string,
  tier: FloodRiskTier,
  startIndex = 0,
): CommuneRiskRow[] {
  return Array.from({ length: count }, (_, idx) => {
    const n = startIndex + idx;
    return {
      commune_code: String(100000 + n),
      commune_name_kh: `ឃុំ-${n}`,
      commune_name_en: `Commune ${String(n).padStart(3, "0")}`,
      province,
      lat: 11.5,
      lng: 104.9,
      tier,
      score: tier === "NORMAL" ? 10 : 60,
      reason: "Steady",
      lead_time_hours: tier === "NORMAL" ? null : 24,
      drivers: [],
      station_id: "033401",
      station_level_m: 6.2,
      estimated: false,
      updated_at: "2026-11-29T07:00:00Z",
    };
  });
}

describe("computeRiskListView", () => {
  test("paginates beyond 100 rows without silent truncation", () => {
    const rows = makeCommunes(250, "Kandal", "WARNING");

    const page1 = computeRiskListView({
      rows,
      province: "ALL",
      tierFilter: null,
      showAll: true,
      pageCount: 1,
    });
    expect(page1.filtered).toHaveLength(250);
    expect(page1.visibleRows).toHaveLength(PAGE_SIZE);
    expect(page1.hasMore).toBe(true);
    expect(page1.remainingCount).toBe(150);

    const page2 = computeRiskListView({
      rows,
      province: "ALL",
      tierFilter: null,
      showAll: true,
      pageCount: 2,
    });
    expect(page2.visibleRows).toHaveLength(200);
    expect(page2.hasMore).toBe(true);
    expect(page2.remainingCount).toBe(50);

    const page3 = computeRiskListView({
      rows,
      province: "ALL",
      tierFilter: null,
      showAll: true,
      pageCount: 3,
    });
    expect(page3.visibleRows).toHaveLength(250);
    expect(page3.hasMore).toBe(false);
    expect(page3.remainingCount).toBe(0);
  });

  test("exports filtered rows when province or tier filters are active", () => {
    const rows = [
      ...makeCommunes(120, "Kandal", "WARNING", 0),
      ...makeCommunes(10, "Kandal", "DANGER", 200),
      ...makeCommunes(30, "Kratie", "WARNING", 300),
    ];

    const byProvinceAndTier = computeRiskListView({
      rows,
      province: "Kandal",
      tierFilter: "WARNING",
      showAll: false,
      pageCount: 1,
    });

    // Page 1 shows 100 rows on screen, but exportRows holds all 120 matching rows
    expect(byProvinceAndTier.visibleRows).toHaveLength(100);
    expect(byProvinceAndTier.exportRows).toHaveLength(120);
    expect(byProvinceAndTier.exportRows.every((r) => r.province === "Kandal")).toBe(true);
    expect(byProvinceAndTier.exportRows.every((r) => r.tier === "WARNING")).toBe(true);
  });

  test("canToggleAll checks filtered.length so a province with 5 rows hides Show all", () => {
    const rows = [
      ...makeCommunes(100, "Kratie", "NORMAL", 0),
      ...makeCommunes(5, "Kandal", "NORMAL", 200),
    ];

    const view = computeRiskListView({
      rows,
      province: "Kandal",
      tierFilter: null,
      showAll: false,
      pageCount: 1,
    });

    expect(view.filtered).toHaveLength(5);
    expect(view.visibleRows).toHaveLength(5);
    expect(view.canToggleAll).toBe(false);
  });

  test("canToggleAll is true when filtered rows exceed DEFAULT_VISIBLE", () => {
    const rows = makeCommunes(15, "Kandal", "ADVISORY");

    const view = computeRiskListView({
      rows,
      province: "Kandal",
      tierFilter: null,
      showAll: false,
      pageCount: 1,
    });

    expect(view.visibleRows).toHaveLength(DEFAULT_VISIBLE);
    expect(view.filtered).toHaveLength(15);
    expect(view.canToggleAll).toBe(true);
  });

  test("canToggleAll is false when a tierFilter is active", () => {
    const rows = makeCommunes(25, "Kandal", "WARNING");
    const view = computeRiskListView({
      rows,
      province: "ALL",
      tierFilter: "WARNING",
      showAll: false,
      pageCount: 1,
    });

    expect(view.canToggleAll).toBe(false);
    expect(view.visibleRows).toHaveLength(25);
  });
});
