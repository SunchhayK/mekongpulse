import type { CommuneRiskRow, FloodRiskTier } from "./api";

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

export const REPLAY_QUICK_JUMPS = ["2026-08-22", "2026-09-13", "2026-09-28"] as const;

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
