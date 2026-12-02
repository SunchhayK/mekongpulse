import type { HydroObservation } from "@/components/HydrographChart";
import type {
  CommuneRiskRow,
  FloodRiskTier,
  HarvestTriageItem,
  StationTelemetry,
} from "./api";

export type ReplayStationStatus = "above_alarm" | "near_alarm" | "below_alarm";
export type ReplayTierInt = 0 | 1 | 2 | 3;

export interface ReplayCommune {
  code: string;
  name_en: string;
  name_kh: string;
  province: string;
  lat: number;
  lng: number;
  station_id: string;
  sar_flood_idx: number | null;
  changes: [number, ReplayTierInt][];
}

export interface ReplayStation {
  id: string;
  name_en: string;
  name_kh: string;
  lat: number;
  lng: number;
  pct_of_alarm: (number | null)[];
  status: (ReplayStationStatus | null)[];
}

export interface ReplayDataset {
  meta: {
    window: [string, string];
    max_lead_days: number;
    replayed_communes: number;
    sar_flooded_communes: number;
  };
  dates: string[];
  stations: ReplayStation[];
  communes: ReplayCommune[];
}

export interface ReplayStationPoint {
  station_id: string;
  name: string;
  lat: number;
  lng: number;
  pct_of_alarm: number | null;
  status: ReplayStationStatus | null;
}

export type ReplayVerificationOutcome = "hit" | "missed" | "false_alarm" | "none";

export interface ReplayVerificationCounts {
  hits: number;
  missed: number;
  falseAlarms: number;
  sarFloodedByDay: number;
}

export const REPLAY_TIERS: readonly FloodRiskTier[] = [
  "NORMAL",
  "ADVISORY",
  "WARNING",
  "DANGER",
];

export const DEFAULT_REPLAY_DATE = "2026-08-22";

export const REPLAY_QUICK_JUMPS = [
  "2026-06-01",
  "2026-08-22",
  "2026-09-13",
  "2026-09-28",
] as const;

export const REPLAY_EVIDENCE_URL =
  "https://github.com/SunchhayK/mekongpulse/blob/main/docs/evidence/backtest.md";

const TIER_DEFAULT_SCORE: readonly number[] = [0, 35, 70, 95];

export function tierIntAtDay(
  changes: readonly [number, ReplayTierInt][],
  dayIdx: number,
): ReplayTierInt {
  let tier: ReplayTierInt = 0;
  for (let i = 0; i < changes.length; i += 1) {
    const [changeDay, changeTier] = changes[i];
    if (changeDay <= dayIdx) {
      tier = changeTier;
    } else {
      break;
    }
  }
  return tier;
}

export function tierAtDay(
  changes: readonly [number, ReplayTierInt][],
  dayIdx: number,
): FloodRiskTier {
  return REPLAY_TIERS[tierIntAtDay(changes, dayIdx)];
}

export function reachedTierInWindow(
  changes: readonly [number, ReplayTierInt][],
  windowStart: number,
  windowEnd: number,
  minTier: ReplayTierInt = 2,
): boolean {
  if (windowEnd < 0) return false;
  const start = Math.max(0, windowStart);
  if (start > windowEnd) return false;

  if (tierIntAtDay(changes, start) >= minTier) {
    return true;
  }

  for (let i = 0; i < changes.length; i += 1) {
    const [changeDay, changeTier] = changes[i];
    if (changeDay <= start) continue;
    if (changeDay > windowEnd) break;
    if (changeTier >= minTier) return true;
  }
  return false;
}

export function classifyReplayOutcome(
  commune: Pick<ReplayCommune, "sar_flood_idx" | "changes">,
  dayIdx: number,
  maxLeadDays: number,
  minTier: ReplayTierInt = 2,
): ReplayVerificationOutcome {
  const sarIdx = commune.sar_flood_idx;
  if (sarIdx !== null) {
    if (sarIdx > dayIdx) return "none";
    const warnedInWindow = reachedTierInWindow(
      commune.changes,
      sarIdx - maxLeadDays,
      sarIdx,
      minTier,
    );
    return warnedInWindow ? "hit" : "missed";
  }

  return reachedTierInWindow(commune.changes, 0, dayIdx, minTier) ? "false_alarm" : "none";
}

export function summarizeReplayDay(
  dataset: ReplayDataset,
  dayIdx: number,
): ReplayVerificationCounts {
  let hits = 0;
  let missed = 0;
  let falseAlarms = 0;
  let sarFloodedByDay = 0;
  const maxLeadDays = dataset.meta.max_lead_days;

  for (let i = 0; i < dataset.communes.length; i += 1) {
    const commune = dataset.communes[i];
    if (commune.sar_flood_idx !== null && commune.sar_flood_idx <= dayIdx) {
      sarFloodedByDay += 1;
    }
    const outcome = classifyReplayOutcome(commune, dayIdx, maxLeadDays);
    if (outcome === "hit") hits += 1;
    else if (outcome === "missed") missed += 1;
    else if (outcome === "false_alarm") falseAlarms += 1;
  }

  return { hits, missed, falseAlarms, sarFloodedByDay };
}

export function buildReplayCommuneRows(
  dataset: ReplayDataset,
  dayIdx: number,
): {
  rows: CommuneRiskRow[];
  sarFloodedCodes: Set<string>;
  outcomes: Map<string, ReplayVerificationOutcome>;
} {
  const dateIso = dataset.dates[dayIdx] ?? dataset.meta.window[0];
  const updatedAt = `${dateIso}T00:00:00Z`;
  const maxLeadDays = dataset.meta.max_lead_days;
  const rows: CommuneRiskRow[] = [];
  const sarFloodedCodes = new Set<string>();
  const outcomes = new Map<string, ReplayVerificationOutcome>();

  for (let i = 0; i < dataset.communes.length; i += 1) {
    const c = dataset.communes[i];
    const tInt = tierIntAtDay(c.changes, dayIdx);
    const tier = REPLAY_TIERS[tInt];

    if (c.sar_flood_idx !== null && c.sar_flood_idx <= dayIdx) {
      sarFloodedCodes.add(c.code);
    }

    const outcome = classifyReplayOutcome(c, dayIdx, maxLeadDays);
    if (outcome !== "none") {
      outcomes.set(c.code, outcome);
    }

    rows.push({
      commune_code: c.code,
      commune_name_kh: c.name_kh,
      commune_name_en: c.name_en,
      province: c.province,
      lat: c.lat,
      lng: c.lng,
      tier,
      score: TIER_DEFAULT_SCORE[tInt],
      reason: "",
      lead_time_hours: null,
      drivers: [],
      station_id: c.station_id,
      station_level_m: null,
      estimated: false,
      updated_at: updatedAt,
    });
  }

  return { rows, sarFloodedCodes, outcomes };
}

export function buildReplayStations(
  dataset: ReplayDataset,
  dayIdx: number,
  locale: string,
): ReplayStationPoint[] {
  return dataset.stations.map((s) => ({
    station_id: s.id,
    name: locale === "km" && s.name_kh ? s.name_kh : s.name_en,
    lat: s.lat,
    lng: s.lng,
    pct_of_alarm: s.pct_of_alarm[dayIdx] ?? null,
    status: s.status[dayIdx] ?? null,
  }));
}

export function defaultReplayDayIndex(dataset: ReplayDataset): number {
  const idx = dataset.dates.indexOf(DEFAULT_REPLAY_DATE);
  return idx >= 0 ? idx : Math.floor(dataset.dates.length / 2);
}

export function formatReplayDate(isoDate: string, locale: string): string {
  const parts = isoDate.split("-").map(Number);
  if (parts.length !== 3 || parts.some((n) => Number.isNaN(n))) return isoDate;
  const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
  try {
    return new Intl.DateTimeFormat(locale === "km" ? "km-KH" : "en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
      timeZone: "UTC",
    }).format(dt);
  } catch {
    return isoDate;
  }
}

export function formatReplayShortDate(isoDate: string, locale: string): string {
  const parts = isoDate.split("-").map(Number);
  if (parts.length !== 3 || parts.some((n) => Number.isNaN(n))) return isoDate;
  const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
  try {
    return new Intl.DateTimeFormat(locale === "km" ? "km-KH" : "en-US", {
      month: "short",
      day: "numeric",
      timeZone: "UTC",
    }).format(dt);
  } catch {
    return isoDate;
  }
}

export interface ReplayStationStageMeta {
  river: string;
  alarm_stage_m: number;
  flood_stage_m: number;
}

/** MRC stage metadata for the 7 replayed gauges (mirrors projects/data/stations.json v1.3.0). */
export const REPLAY_STATION_STAGE_FALLBACK: Readonly<Record<string, ReplayStationStageMeta>> = {
  "014501": { river: "Mekong", alarm_stage_m: 10.7, flood_stage_m: 12.0 },
  "014901": { river: "Mekong", alarm_stage_m: 22.0, flood_stage_m: 23.0 },
  "019802": { river: "Mekong", alarm_stage_m: 15.2, flood_stage_m: 16.2 },
  "019806": { river: "Mekong", alarm_stage_m: 7.5, flood_stage_m: 8.0 },
  "020102": { river: "Tonlesap", alarm_stage_m: 9.5, flood_stage_m: 10.0 },
  "033401": { river: "Bassac", alarm_stage_m: 10.5, flood_stage_m: 12.0 },
  "033402": { river: "Bassac", alarm_stage_m: 7.9, flood_stage_m: 8.4 },
};

function round(value: number, digits: number): number {
  const f = 10 ** digits;
  return Math.round(value * f) / f;
}

function levelFromPct(pct: number, alarmStageM: number): number {
  return round((pct / 100) * alarmStageM, 2);
}

/** Replay recorded_at for a dataset date: the 07:00 Cambodia-time MRC daily reading. */
export function replayRecordedAt(dateIso: string): string {
  return `${dateIso}T07:00:00+07:00`;
}

export function buildReplayStationTelemetry(
  dataset: ReplayDataset,
  dayIdx: number,
  liveStations: readonly StationTelemetry[],
  locale: string,
): StationTelemetry[] {
  const dateIso = dataset.dates[dayIdx] ?? dataset.meta.window[0];
  const recordedAt = replayRecordedAt(dateIso);
  const out: StationTelemetry[] = [];

  for (const s of dataset.stations) {
    const live = liveStations.find((st) => st.station_id === s.id);
    const fallback = REPLAY_STATION_STAGE_FALLBACK[s.id];
    const alarm = live?.alarm_stage_m ?? fallback?.alarm_stage_m;
    const flood = live?.flood_stage_m ?? fallback?.flood_stage_m;
    if (alarm == null || flood == null) continue;

    // Most recent non-null reading on or before dayIdx, and the one before that.
    let curIdx = -1;
    for (let i = Math.min(dayIdx, s.pct_of_alarm.length - 1); i >= 0; i -= 1) {
      if (s.pct_of_alarm[i] != null) {
        curIdx = i;
        break;
      }
    }
    let prevIdx = -1;
    for (let i = curIdx - 1; i >= 0; i -= 1) {
      if (s.pct_of_alarm[i] != null) {
        prevIdx = i;
        break;
      }
    }

    const level = curIdx >= 0 ? levelFromPct(s.pct_of_alarm[curIdx] as number, alarm) : 0;
    const stale = curIdx !== dayIdx;
    let rate = 0;
    if (!stale && prevIdx >= 0) {
      const prevLevel = levelFromPct(s.pct_of_alarm[prevIdx] as number, alarm);
      rate = round((level - prevLevel) / (24 * (curIdx - prevIdx)), 3);
    }

    out.push({
      station_id: s.id,
      name: locale === "km" && s.name_kh ? s.name_kh : s.name_en,
      river: live?.river ?? fallback?.river ?? "",
      lat: s.lat,
      lng: s.lng,
      level_m: level,
      alarm_stage_m: alarm,
      flood_stage_m: flood,
      rate_of_rise_m_per_hr: rate,
      recorded_at: recordedAt,
      is_stale_fallback: stale,
      source: "replay",
      staleness_minutes: stale && curIdx >= 0 ? (dayIdx - curIdx) * 1440 : null,
    });
  }
  return out;
}

export function buildReplayHydrograph(
  dataset: ReplayDataset,
  stationId: string,
  dayIdx: number,
  alarmStageM: number,
): HydroObservation[] {
  const station = dataset.stations.find((s) => s.id === stationId);
  if (!station) return [];
  const points: HydroObservation[] = [];
  const last = Math.min(dayIdx, dataset.dates.length - 1, station.pct_of_alarm.length - 1);
  for (let i = 0; i <= last; i += 1) {
    const pct = station.pct_of_alarm[i];
    if (pct == null) continue;
    points.push({
      // 00:00Z == 07:00 Cambodia time, matching replayRecordedAt().
      timestamp: `${dataset.dates[i]}T00:00:00Z`,
      waterLevelMeters: levelFromPct(pct, alarmStageM),
    });
  }
  return points;
}

const TRIAGE_SEVERITY: Record<FloodRiskTier, number> = {
  NORMAL: 0,
  ADVISORY: 1,
  WARNING: 2,
  DANGER: 3,
};

const TRIAGE_ACTIONS: Record<
  Exclude<FloodRiskTier, "NORMAL">,
  { code: string; en: string; kh: string; urgency: string }
> = {
  DANGER: {
    code: "EMERGENCY_HARVEST",
    en: "Emergency harvest acceleration",
    kh: "ប្រមូលផលបន្ទាន់",
    urgency: "immediate",
  },
  WARNING: {
    code: "PREPARE_HARVEST_DRAIN",
    en: "Prepare rapid harvest & drain paddies",
    kh: "ត្រៀមប្រមូលផល និងបង្ហូរទឹក",
    urgency: "high",
  },
  ADVISORY: {
    code: "HOLD_FERTILIZER_MONITOR",
    en: "Hold fertilizer & monitor water",
    kh: "ផ្អាកដាក់ជី និងតាមដានទឹក",
    urgency: "watch",
  },
};

export const REPLAY_TRIAGE_LIMIT = 25;

export function buildReplayHarvestTriage(
  rows: readonly CommuneRiskRow[],
  dateLabel: string,
): HarvestTriageItem[] {
  return rows
    .filter((r) => r.tier !== "NORMAL")
    .slice()
    .sort(
      (a, b) =>
        TRIAGE_SEVERITY[b.tier] - TRIAGE_SEVERITY[a.tier] ||
        b.score - a.score ||
        a.commune_code.localeCompare(b.commune_code),
    )
    .slice(0, REPLAY_TRIAGE_LIMIT)
    .map((r, i) => {
      const action = TRIAGE_ACTIONS[r.tier as Exclude<FloodRiskTier, "NORMAL">];
      return {
        rank: i + 1,
        commune_code: r.commune_code,
        commune_name_en: r.commune_name_en,
        commune_name_kh: r.commune_name_kh,
        province: r.province,
        tier: r.tier,
        score: r.score,
        lead_time_hours: r.lead_time_hours,
        crop_stage: "RIPENING",
        action_code: action.code,
        action_title_en: action.en,
        action_title_kh: action.kh,
        urgency: action.urgency,
        provenance: [`2026 Replay · ${dateLabel}`],
      };
    });
}

export function applyScenarioStationDeltas(
  liveStations: readonly StationTelemetry[],
  deltas: Readonly<Record<string, number>>,
): StationTelemetry[] {
  return liveStations.map((s) => {
    const delta = deltas[s.station_id];
    if (delta == null || delta === 0) return s;
    return { ...s, level_m: round(s.level_m + delta, 2) };
  });
}
