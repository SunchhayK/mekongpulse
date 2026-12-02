import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const TEST_DIR = dirname(fileURLToPath(import.meta.url));
import {
  buildReplayCommuneRows,
  buildReplayStations,
  classifyReplayOutcome,
  defaultReplayDayIndex,
  reachedTierInWindow,
  summarizeReplayDay,
  tierAtDay,
  tierIntAtDay,
  type ReplayDataset,
  type ReplayTierInt,
} from "../replay-utils";

function flattenKeys(obj: Record<string, unknown>, prefix = ""): string[] {
  const keys: string[] = [];
  for (const [k, v] of Object.entries(obj)) {
    const path = prefix ? `${prefix}.${k}` : k;
    if (v !== null && typeof v === "object" && !Array.isArray(v)) {
      keys.push(...flattenKeys(v as Record<string, unknown>, path));
    } else {
      keys.push(path);
    }
  }
  return keys.sort();
}

describe("transition-array tier lookup", () => {
  test("returns NORMAL (0) for empty changes or days before first transition", () => {
    expect(tierIntAtDay([], 0)).toBe(0);
    expect(tierIntAtDay([], 82)).toBe(0);
    expect(tierAtDay([], 82)).toBe("NORMAL");

    const changes: [number, ReplayTierInt][] = [
      [10, 1],
      [20, 2],
      [25, 3],
      [30, 1],
      [40, 0],
    ];
    expect(tierIntAtDay(changes, 0)).toBe(0);
    expect(tierIntAtDay(changes, 9)).toBe(0);
    expect(tierAtDay(changes, 10)).toBe("ADVISORY");
    expect(tierAtDay(changes, 19)).toBe("ADVISORY");
    expect(tierAtDay(changes, 20)).toBe("WARNING");
    expect(tierAtDay(changes, 25)).toBe("DANGER");
    expect(tierAtDay(changes, 29)).toBe("DANGER");
    expect(tierAtDay(changes, 30)).toBe("ADVISORY");
    expect(tierAtDay(changes, 40)).toBe("NORMAL");
    expect(tierAtDay(changes, 152)).toBe("NORMAL");
  });

  test("reachedTierInWindow detects tiers held into or entered during the window", () => {
    const changes: [number, ReplayTierInt][] = [
      [10, 2],
      [15, 0],
      [40, 3],
      [45, 1],
    ];
    // Already WARNING at windowStart = 12
    expect(reachedTierInWindow(changes, 12, 20, 2)).toBe(true);
    // Dropped to NORMAL before window [16, 39]
    expect(reachedTierInWindow(changes, 16, 39, 2)).toBe(false);
    // Entered DANGER inside window [30, 40]
    expect(reachedTierInWindow(changes, 30, 40, 2)).toBe(true);
    // Only ADVISORY on [45, 60]
    expect(reachedTierInWindow(changes, 45, 60, 2)).toBe(false);
    expect(reachedTierInWindow(changes, 45, 60, 1)).toBe(true);
  });
});

describe("hit / missed / false-alarm classification", () => {
  test("classifies hits within 14-day lead window up to SAR flood date", () => {
    // Flooded on day 83, reached WARNING on day 69 (exact 14-day lead)
    const exactBoundary = {
      sar_flood_idx: 83,
      changes: [
        [69, 2],
        [70, 0],
      ] as [number, ReplayTierInt][],
    };
    expect(classifyReplayOutcome(exactBoundary, 82, 14)).toBe("none");
    expect(classifyReplayOutcome(exactBoundary, 83, 14)).toBe("hit");
    expect(classifyReplayOutcome(exactBoundary, 152, 14)).toBe("hit");

    // Flooded on day 83, reached DANGER on day 83 (0-day lead)
    const sameDay = {
      sar_flood_idx: 83,
      changes: [[83, 3]] as [number, ReplayTierInt][],
    };
    expect(classifyReplayOutcome(sameDay, 83, 14)).toBe("hit");
  });

  test("classifies missed when SAR flooded without WARNING+ in 14d window", () => {
    // Only ADVISORY
    const advisoryOnly = {
      sar_flood_idx: 83,
      changes: [[75, 1]] as [number, ReplayTierInt][],
    };
    expect(classifyReplayOutcome(advisoryOnly, 83, 14)).toBe("missed");

    // Warned too early (day 60-65, >14d before day 83)
    const tooEarly = {
      sar_flood_idx: 83,
      changes: [
        [60, 2],
        [66, 0],
      ] as [number, ReplayTierInt][],
    };
    expect(classifyReplayOutcome(tooEarly, 83, 14)).toBe("missed");

    // Warned only after SAR flood (day 85)
    const tooLate = {
      sar_flood_idx: 83,
      changes: [[85, 3]] as [number, ReplayTierInt][],
    };
    expect(classifyReplayOutcome(tooLate, 83, 14)).toBe("missed");
    expect(classifyReplayOutcome(tooLate, 90, 14)).toBe("missed");
  });

  test("classifies false alarms on never-SAR-flooded communes once WARNING+ is reached", () => {
    const neverFlooded = {
      sar_flood_idx: null,
      changes: [
        [50, 1],
        [80, 2],
        [85, 0],
      ] as [number, ReplayTierInt][],
    };
    expect(classifyReplayOutcome(neverFlooded, 79, 14)).toBe("none");
    expect(classifyReplayOutcome(neverFlooded, 80, 14)).toBe("false_alarm");
    expect(classifyReplayOutcome(neverFlooded, 100, 14)).toBe("false_alarm");
  });
});

describe("exported wet-2026.json integrity", () => {
  const replayPath = resolve(TEST_DIR, "../../../public/replay/wet-2026.json");
  const raw = readFileSync(replayPath, "utf-8");
  const dataset = JSON.parse(raw) as ReplayDataset;

  test("contains no raw MRC level_m field and matches 2026 wet-season metadata", () => {
    expect(raw.includes("level_m")).toBe(false);
    expect(dataset.dates).toHaveLength(153);
    expect(dataset.dates[0]).toBe("2026-06-01");
    expect(dataset.dates[152]).toBe("2026-10-31");
    expect(dataset.communes).toHaveLength(1157);
    expect(dataset.stations).toHaveLength(7);
    expect(dataset.meta.replayed_communes).toBe(1157);
    expect(dataset.meta.sar_flooded_communes).toBe(369);
    expect(dataset.meta.max_lead_days).toBe(14);
  });

  test("defaults to 2026-08-22 with Stung Treng above alarm and DANGER communes", () => {
    const defaultIdx = defaultReplayDayIndex(dataset);
    expect(dataset.dates[defaultIdx]).toBe("2026-08-22");

    const { rows } = buildReplayCommuneRows(dataset, defaultIdx);
    const dangerCount = rows.filter((r) => r.tier === "DANGER").length;
    expect(dangerCount).toBeGreaterThan(0);

    const stations = buildReplayStations(dataset, defaultIdx, "en");
    const stungTreng = stations.find((s) => s.station_id === "014501");
    expect(stungTreng?.status).toBe("above_alarm");
    expect(stungTreng?.pct_of_alarm).toBeGreaterThanOrEqual(100);
  });

  test("end-of-season verification counts match scored-2026-sentinel1.json WARNING+ totals", () => {
    const endCounts = summarizeReplayDay(dataset, dataset.dates.length - 1);
    expect(endCounts.hits).toBe(45);
    expect(endCounts.missed).toBe(324);
    expect(endCounts.falseAlarms).toBe(58);
    expect(endCounts.sarFloodedByDay).toBe(369);
  });
});

describe("i18n message key parity", () => {
  test("en.json and km.json have exact 1:1 key parity", () => {
    const enPath = resolve(TEST_DIR, "../../messages/en.json");
    const kmPath = resolve(TEST_DIR, "../../messages/km.json");
    const en = JSON.parse(readFileSync(enPath, "utf-8")) as Record<string, unknown>;
    const km = JSON.parse(readFileSync(kmPath, "utf-8")) as Record<string, unknown>;
    expect(flattenKeys(en)).toEqual(flattenKeys(km));
  });
});
