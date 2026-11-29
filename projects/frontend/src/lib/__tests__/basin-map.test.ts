import { describe, expect, test } from "bun:test";
import type { CommuneRiskRow } from "../api";
import {
  clusterElevatedPoints,
  COMMUNE_HIT_RADIUS_PX,
  filterCommunesByTier,
  hitTestCandidates,
  type HitCandidate,
  type ProjectedPoint,
} from "../basin-map-utils";

function makeCommune(code: string, tier: CommuneRiskRow["tier"]): CommuneRiskRow {
  return {
    commune_code: code,
    commune_name_kh: `ឃុំ-${code}`,
    commune_name_en: `Commune ${code}`,
    province: "Kandal",
    lat: 11.5,
    lng: 104.9,
    tier,
    score: tier === "NORMAL" ? 5 : 70,
    reason: "",
    lead_time_hours: null,
    drivers: [],
    station_id: "033401",
    station_level_m: 6.0,
    estimated: false,
    updated_at: "2026-11-29T07:00:00Z",
  };
}

describe("filterCommunesByTier", () => {
  test("returns all communes when tierFilter is null or undefined", () => {
    const communes = [
      makeCommune("1", "NORMAL"),
      makeCommune("2", "ADVISORY"),
      makeCommune("3", "WARNING"),
      makeCommune("4", "DANGER"),
    ];
    expect(filterCommunesByTier(communes, null)).toHaveLength(4);
    expect(filterCommunesByTier(communes, undefined)).toHaveLength(4);
  });

  test("filters communes strictly to the requested tier", () => {
    const communes = [
      makeCommune("1", "NORMAL"),
      makeCommune("2", "ADVISORY"),
      makeCommune("3", "WARNING"),
      makeCommune("4", "WARNING"),
    ];
    const filtered = filterCommunesByTier(communes, "WARNING");
    expect(filtered.map((c) => c.commune_code)).toEqual(["3", "4"]);
  });
});

describe("hitTestCandidates (NORMAL tappable within 22px radius)", () => {
  test("uses a 22px hit radius (>= 44px touch diameter)", () => {
    expect(COMMUNE_HIT_RADIUS_PX).toBe(22);
    expect(COMMUNE_HIT_RADIUS_PX * 2).toBeGreaterThanOrEqual(44);
  });

  test("selects a NORMAL commune within 22px and rejects clicks outside 22px", () => {
    const candidates: HitCandidate<string>[] = [
      { kind: "normal", x: 100, y: 100, severity: 0, payload: "commune-normal" },
    ];

    const inside = hitTestCandidates(candidates, 120, 100, COMMUNE_HIT_RADIUS_PX);
    expect(inside?.candidate.payload).toBe("commune-normal");

    const outside = hitTestCandidates(candidates, 125, 100, COMMUNE_HIT_RADIUS_PX);
    expect(outside).toBeNull();
  });

  test("prioritizes elevated communes over NORMAL communes when both are within 22px", () => {
    const candidates: HitCandidate<string>[] = [
      { kind: "normal", x: 100, y: 100, severity: 0, payload: "normal-close" },
      { kind: "elevated", x: 112, y: 100, severity: 3, payload: "danger-nearby" },
    ];

    const hit = hitTestCandidates(candidates, 102, 100, COMMUNE_HIT_RADIUS_PX);
    expect(hit?.candidate.payload).toBe("danger-nearby");
  });
});

describe("clusterElevatedPoints", () => {
  test("clusters nearby elevated communes at low zoom (zoom <= 8)", () => {
    const points: ProjectedPoint<string>[] = [
      { item: "warn-1", x: 100, y: 100, severity: 2 },
      { item: "danger-1", x: 108, y: 104, severity: 3 },
      { item: "adv-1", x: 105, y: 110, severity: 1 },
      { item: "far-warn", x: 260, y: 260, severity: 2 },
    ];

    const clustersAt7 = clusterElevatedPoints(points, 7);
    expect(clustersAt7).toHaveLength(2);

    const grouped = clustersAt7.find((c) => c.count === 3);
    expect(grouped).toBeDefined();
    expect(grouped?.maxSeverity).toBe(3);
    expect(grouped?.representative).toBe("danger-1");

    const single = clustersAt7.find((c) => c.count === 1);
    expect(single?.representative).toBe("far-warn");

    // Boundary zoom = 8 also clusters
    const clustersAt8 = clusterElevatedPoints(points, 8);
    expect(clustersAt8).toHaveLength(2);
  });

  test("does not cluster elevated communes above zoom 8", () => {
    const points: ProjectedPoint<string>[] = [
      { item: "warn-1", x: 100, y: 100, severity: 2 },
      { item: "danger-1", x: 105, y: 102, severity: 3 },
    ];

    const unclustered = clusterElevatedPoints(points, 9);
    expect(unclustered).toHaveLength(2);
    expect(unclustered.every((c) => c.count === 1)).toBe(true);
  });
});
