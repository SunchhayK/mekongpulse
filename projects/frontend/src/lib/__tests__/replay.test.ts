import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const TEST_DIR = dirname(fileURLToPath(import.meta.url));
import type { CommuneRiskRow, StationTelemetry } from "../api";
import {
  applyScenarioStationDeltas,
  buildReplayCommuneRows,
  buildSyntheticCommuneDialog,
  buildReplayHarvestTriage,
  buildReplayHydrograph,
  buildReplayStations,
  buildReplayStationTelemetry,
  REPLAY_QUICK_JUMPS,
  REPLAY_STATION_STAGE_FALLBACK,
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

describe("full-page replay helpers", () => {
  const replayPath = resolve(TEST_DIR, "../../../public/replay/wet-2026.json");
  const dataset = JSON.parse(readFileSync(replayPath, "utf-8")) as ReplayDataset;
  const stationsJson = JSON.parse(
    readFileSync(resolve(TEST_DIR, "../../../../data/stations.json"), "utf-8"),
  ) as { stations: { id: string; river: string; alarm_stage_m: number; flood_stage_m: number }[] };
  const JUNE_1 = dataset.dates.indexOf("2026-06-01");
  const AUG_22 = dataset.dates.indexOf("2026-08-22");

  test("quick jumps include June 1 and every jump date exists in the dataset", () => {
    expect([...REPLAY_QUICK_JUMPS]).toEqual([
      "2026-06-01",
      "2026-08-22",
      "2026-09-13",
      "2026-09-28",
    ]);
    for (const d of REPLAY_QUICK_JUMPS) expect(dataset.dates.indexOf(d)).toBeGreaterThanOrEqual(0);
  });

  test("stage fallback mirrors projects/data/stations.json for every replayed gauge", () => {
    for (const s of dataset.stations) {
      const canon = stationsJson.stations.find((c) => c.id === s.id);
      const fb = REPLAY_STATION_STAGE_FALLBACK[s.id];
      expect(canon).toBeDefined();
      expect(fb).toEqual({
        river: canon!.river,
        alarm_stage_m: canon!.alarm_stage_m,
        flood_stage_m: canon!.flood_stage_m,
      });
    }
  });

  describe("buildReplayStationTelemetry", () => {
    test("Stung Treng is far below alarm on June 1 and above alarm on Aug 22", () => {
      const june = buildReplayStationTelemetry(dataset, JUNE_1, [], "en");
      const aug = buildReplayStationTelemetry(dataset, AUG_22, [], "en");
      expect(june).toHaveLength(7);
      const stJune = june.find((s) => s.station_id === "014501")!;
      const stAug = aug.find((s) => s.station_id === "014501")!;
      expect(stJune.level_m).toBe(Math.round(0.325 * 10.7 * 100) / 100);
      expect(stJune.level_m).toBeLessThan(stJune.alarm_stage_m);
      expect(stJune.rate_of_rise_m_per_hr).toBe(0);
      expect(stAug.level_m).toBeGreaterThan(stAug.alarm_stage_m);
      expect(stAug.recorded_at).toBe("2026-08-22T07:00:00+07:00");
      expect(stAug.source).toBe("replay");
      expect(stAug.is_stale_fallback).toBe(false);
      expect(stAug.river).toBe("Mekong");
    });

    test("24h rise rate comes from the previous day's level", () => {
      const st = buildReplayStationTelemetry(dataset, AUG_22, [], "en").find(
        (s) => s.station_id === "014501",
      )!;
      const prev = Math.round((dataset.stations[0].pct_of_alarm[AUG_22 - 1]! / 100) * 10.7 * 100) / 100;
      expect(st.rate_of_rise_m_per_hr).toBe(Math.round(((st.level_m - prev) / 24) * 1000) / 1000);
      expect(st.rate_of_rise_m_per_hr).toBeGreaterThan(0);
    });

    test("carries the previous reading forward on a missing MRC tick", () => {
      const nullIdx = dataset.stations[0].pct_of_alarm.indexOf(null);
      expect(nullIdx).toBeGreaterThan(0);
      const before = buildReplayStationTelemetry(dataset, nullIdx - 1, [], "en")[0];
      const gap = buildReplayStationTelemetry(dataset, nullIdx, [], "en")[0];
      expect(gap.level_m).toBe(before.level_m);
      expect(gap.is_stale_fallback).toBe(true);
      expect(gap.rate_of_rise_m_per_hr).toBe(0);
      expect(gap.staleness_minutes).toBe(1440);
    });

    test("prefers live stage metadata and localizes names", () => {
      const live = [
        {
          station_id: "014501",
          name: "Stung Treng",
          river: "Mekong River",
          level_m: 3,
          alarm_stage_m: 10,
          flood_stage_m: 11,
          rate_of_rise_m_per_hr: 0,
          recorded_at: "2026-12-01T07:00:00+07:00",
          is_stale_fallback: false,
          source: "mrc",
          staleness_minutes: 0,
        },
      ] satisfies StationTelemetry[];
      const km = buildReplayStationTelemetry(dataset, JUNE_1, live, "km");
      expect(km[0].alarm_stage_m).toBe(10);
      expect(km[0].river).toBe("Mekong River");
      expect(km[0].level_m).toBe(3.25);
      expect(km[0].name).toBe(dataset.stations[0].name_kh);
    });
  });

  describe("buildReplayHydrograph", () => {
    test("point count grows from June 1 to Aug 22 and matches alarm * pct / 100", () => {
      const june = buildReplayHydrograph(dataset, "014501", JUNE_1, 10.7);
      const aug = buildReplayHydrograph(dataset, "014501", AUG_22, 10.7);
      expect(june).toHaveLength(1);
      expect(aug).toHaveLength(AUG_22 + 1);
      expect(june[0].waterLevelMeters).toBe(Math.round(0.325 * 10.7 * 100) / 100);
      const last = aug[aug.length - 1];
      expect(last.timestamp.startsWith("2026-08-22")).toBe(true);
      expect(last.waterLevelMeters).toBe(
        Math.round((dataset.stations[0].pct_of_alarm[AUG_22]! / 100) * 10.7 * 100) / 100,
      );
    });

    test("skips null days and returns [] for unknown stations", () => {
      const nulls = dataset.stations[0].pct_of_alarm.filter((v) => v === null).length;
      const all = buildReplayHydrograph(dataset, "014501", dataset.dates.length - 1, 10.7);
      expect(all).toHaveLength(dataset.dates.length - nulls);
      expect(buildReplayHydrograph(dataset, "999999", AUG_22, 10)).toEqual([]);
    });
  });

  describe("buildReplayHarvestTriage", () => {
    const row = (code: string, tier: CommuneRiskRow["tier"], score: number): CommuneRiskRow => ({
      commune_code: code,
      commune_name_kh: `kh-${code}`,
      commune_name_en: `en-${code}`,
      province: "Kratie",
      lat: null,
      lng: null,
      tier,
      score,
      reason: "",
      lead_time_hours: null,
      drivers: [],
      station_id: null,
      station_level_m: null,
      estimated: false,
      updated_at: "2026-08-22T00:00:00Z",
    });

    test("ranks DANGER > WARNING > ADVISORY, then score, then code", () => {
      const items = buildReplayHarvestTriage(
        [
          row("c", "ADVISORY", 35),
          row("b", "WARNING", 70),
          row("z", "NORMAL", 0),
          row("a", "DANGER", 95),
          row("e", "WARNING", 80),
          row("d", "WARNING", 70),
        ],
        "Aug 22, 2026",
      );
      expect(items.map((i) => i.commune_code)).toEqual(["a", "e", "b", "d", "c"]);
      expect(items.map((i) => i.rank)).toEqual([1, 2, 3, 4, 5]);
      expect(items[0].action_title_en).toBe("Emergency harvest acceleration");
      expect(items[0].action_title_kh).toBe("ប្រមូលផលបន្ទាន់");
      expect(items[1].action_title_en).toBe("Prepare rapid harvest & drain paddies");
      expect(items[4].action_title_kh).toBe("ផ្អាកដាក់ជី និងតាមដានទឹក");
      expect(items[0].crop_stage).toBe("RIPENING");
      expect(items[0].provenance).toEqual(["2026 Replay · Aug 22, 2026"]);
    });

    test("is empty when every commune is NORMAL and caps at 25", () => {
      expect(buildReplayHarvestTriage([row("a", "NORMAL", 0)], "Jun 1, 2026")).toEqual([]);
      const many = Array.from({ length: 40 }, (_, i) => row(`c${i}`, "WARNING", 70));
      expect(buildReplayHarvestTriage(many, "x")).toHaveLength(25);
    });

    test("Aug 22 replay produces DANGER-led triage", () => {
      const aug = buildReplayHarvestTriage(buildReplayCommuneRows(dataset, AUG_22).rows, "Aug 22");
      expect(aug.length).toBeGreaterThan(0);
      expect(aug[0].tier).toBe("DANGER");
    });
  });

  describe("applyScenarioStationDeltas", () => {
    test("updates only overridden stations without mutating input", () => {
      const base: StationTelemetry[] = buildReplayStationTelemetry(dataset, AUG_22, [], "en");
      const snapshot = JSON.parse(JSON.stringify(base));
      const out = applyScenarioStationDeltas(base, { "014501": 0.5, "999999": 2 });
      expect(base).toEqual(snapshot);
      expect(out).toHaveLength(base.length);
      expect(out[0].level_m).toBe(Math.round((base[0].level_m + 0.5) * 100) / 100);
      expect(out[0]).not.toBe(base[0]);
      for (let i = 1; i < base.length; i += 1) expect(out[i]).toBe(base[i]);
    });
  });
});

describe("buildSyntheticCommuneDialog", () => {
  const baseRow: CommuneRiskRow = {
    commune_code: "080101",
    commune_name_kh: "ព្រែកតាកូវ",
    commune_name_en: "Prek Takov",
    province: "Kandal",
    lat: 11.5,
    lng: 104.9,
    tier: "NORMAL",
    score: 0,
    reason: "",
    lead_time_hours: null,
    drivers: [],
    station_id: "019806",
    station_level_m: null,
    estimated: false,
    updated_at: "2026-08-20T00:00:00Z",
  };
  const baseStation: StationTelemetry = {
    station_id: "019806",
    name: "Phnom Penh Port",
    river: "Mekong",
    lat: 11.57,
    lng: 104.93,
    level_m: 8.25,
    alarm_stage_m: 7.5,
    flood_stage_m: 8.0,
    rate_of_rise_m_per_hr: 0.005,
    recorded_at: "2026-08-20T07:00:00+07:00",
    is_stale_fallback: false,
    source: "replay",
    staleness_minutes: null,
  };
  const liveRow: CommuneRiskRow = {
    ...baseRow,
    tier: "NORMAL",
    score: 5,
    updated_at: "2026-12-02T14:51:00Z",
  };

  test("replay DANGER commune on 2026-08-20 grounds bulletin in replayed numbers", () => {
    const d = buildSyntheticCommuneDialog({
      mode: "replay",
      dateIso: "2026-08-20",
      dateLabel: "Aug 20, 2026",
      row: { ...baseRow, tier: "DANGER", score: 95, drivers: ["river_above_flood_stage"] },
      station: baseStation,
      liveRow,
    });
    expect(d.mode).toBe("replay");
    expect(d.tier).toBe("DANGER");
    expect(d.liveTier).toBe("NORMAL");
    expect(d.score).toBe(95);
    expect(d.station).toEqual({
      stationId: "019806",
      name: "Phnom Penh Port",
      levelM: 8.25,
      alarmM: 7.5,
      floodM: 8.0,
      marginToAlarmM: -0.75,
      marginToFloodM: -0.25,
      delta24hM: 0.12,
      appliedDeltaM: null,
      appliedRainDeltaMm: null,
    });
    for (const text of [d.bulletinKh, d.bulletinEn]) {
      expect(text).toContain("Aug 20, 2026");
      expect(text).toContain("8.25");
      expect(text).toContain("Phnom Penh Port");
      expect(text).toContain("+0.12");
      expect(text).not.toContain("2026-12-02");
      expect(text).not.toContain("Dec");
      expect(text).not.toMatch(/\bmm\b|មីលីម៉ែត្រ/);
    }
    expect(d.bulletinEn).toContain("DANGER");
    expect(d.bulletinKh).toContain("គ្រោះថ្នាក់");
    expect(d.bulletinEn).toContain("above the flood stage");
    expect(d.bulletinEn).toContain("historical replay");
    expect(d.bulletinEn).toContain("river_above_flood_stage");
    expect(d.directives.map((x) => x.action_code)).toContain("EMERGENCY_HARVEST");
    for (const dir of d.directives) {
      expect(dir.title_kh.length).toBeGreaterThan(0);
      expect(dir.instruction_en.length).toBeGreaterThan(0);
    }
  });

  test("replay WARNING commune maps to WARNING directives", () => {
    const d = buildSyntheticCommuneDialog({
      mode: "replay",
      dateIso: "2026-08-20",
      dateLabel: "Aug 20, 2026",
      row: { ...baseRow, tier: "WARNING", score: 70 },
      station: baseStation,
    });
    expect(d.liveTier).toBeUndefined();
    expect(d.directives.map((x) => x.action_code)).toEqual([
      "PREPARE_HARVEST_DRAIN",
      "PROTECT_INPUTS",
    ]);
  });

  test("replay NORMAL commune on 2026-06-01 stays calm and below alarm", () => {
    const d = buildSyntheticCommuneDialog({
      mode: "replay",
      dateIso: "2026-06-01",
      dateLabel: "Jun 1, 2026",
      row: baseRow,
      station: { ...baseStation, level_m: 3.1, rate_of_rise_m_per_hr: -0.002 },
      liveRow,
    });
    expect(d.tier).toBe("NORMAL");
    expect(d.station?.marginToAlarmM).toBe(4.4);
    expect(d.station?.delta24hM).toBe(-0.05);
    for (const text of [d.bulletinKh, d.bulletinEn]) {
      expect(text).toContain("Jun 1, 2026");
      expect(text).toContain("3.10");
      expect(text).toContain("-0.05");
      expect(text).not.toContain("Dec");
    }
    expect(d.bulletinEn).toContain("NORMAL");
    expect(d.bulletinEn).toContain("below the alarm stage");
    expect(d.directives.map((x) => x.action_code)).toEqual(["ROUTINE_FARMING"]);
  });

  test("replay without a linked gauge returns null station and still builds a bulletin", () => {
    const d = buildSyntheticCommuneDialog({
      mode: "replay",
      dateIso: "2026-09-13",
      dateLabel: "Sep 13, 2026",
      row: { ...baseRow, station_id: null, tier: "ADVISORY", score: 35 },
    });
    expect(d.station).toBeNull();
    expect(d.bulletinEn).toContain("Sep 13, 2026");
    expect(d.directives.map((x) => x.action_code)).toEqual(["HOLD_FERTILIZER_MONITOR"]);
  });

  test("scenario shows live→simulated shift, applied deltas, and crop-stage directive", () => {
    const d = buildSyntheticCommuneDialog({
      mode: "scenario",
      row: { ...baseRow, tier: "WARNING", score: 72, lead_time_hours: 36 },
      liveRow,
      station: { ...baseStation, level_m: 7.2, source: "mrc" },
      stationDeltaM: 1.2,
      rainDeltaMm: 90,
      cropStage: "RIPENING",
    });
    expect(d.mode).toBe("scenario");
    expect(d.liveTier).toBe("NORMAL");
    expect(d.tier).toBe("WARNING");
    expect(d.leadTimeHours).toBe(36);
    expect(d.station?.appliedDeltaM).toBe(1.2);
    expect(d.station?.appliedRainDeltaMm).toBe(90);
    expect(d.station?.levelM).toBe(7.2);
    for (const text of [d.bulletinKh, d.bulletinEn]) {
      expect(text).toContain("+1.20");
      expect(text).toContain("+90");
      expect(text).toContain("7.20");
    }
    expect(d.bulletinEn).toContain("NORMAL → simulated WARNING");
    expect(d.bulletinKh).toContain("សុវត្ថិភាព → ក្លែងធ្វើ ព្រមាន");
    expect(d.bulletinEn).not.toContain("historical replay");
    const codes = d.directives.map((x) => x.action_code);
    expect(codes).toContain("PREPARE_HARVEST_DRAIN");
    expect(codes).toContain("CROP_RIPENING_HARVEST_FIRST");

    const tillering = buildSyntheticCommuneDialog({
      mode: "scenario",
      row: { ...baseRow, tier: "WARNING", score: 72 },
      station: baseStation,
      stationDeltaM: 1.2,
      cropStage: "TILLERING",
    });
    expect(tillering.directives.map((x) => x.action_code)).toContain("CROP_TILLERING_DELAY");
    expect(tillering.directives.map((x) => x.action_code)).not.toContain(
      "CROP_RIPENING_HARVEST_FIRST",
    );
  });

  test("scenario NORMAL commune skips crop directive and omits shift when tier unchanged", () => {
    const d = buildSyntheticCommuneDialog({
      mode: "scenario",
      row: baseRow,
      liveRow,
      station: baseStation,
      cropStage: "RIPENING",
    });
    expect(d.directives.map((x) => x.action_code)).toEqual(["ROUTINE_FARMING"]);
    expect(d.bulletinEn).not.toContain("→");
    expect(d.station?.appliedDeltaM).toBeNull();
  });
});
