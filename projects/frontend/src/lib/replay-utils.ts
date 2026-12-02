import type { HydroObservation } from "@/components/HydrographChart";
import type {
  CommuneRiskRow,
  CropStage,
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

/* ------------------------------------------------------------------ */
/* Synthetic commune dialog (Replay / What-if): no live API calls      */
/* ------------------------------------------------------------------ */

/** Map/list commune row as used by the dashboard. */
export type CommuneRisk = CommuneRiskRow;

export type AssessmentDialogContext =
  | {
      mode: "replay";
      dateIso: string;
      dateLabel: string;
      row: CommuneRisk;
      station?: StationTelemetry;
      liveRow?: CommuneRisk;
    }
  | {
      mode: "scenario";
      row: CommuneRisk;
      liveRow?: CommuneRisk;
      station?: StationTelemetry;
      stationDeltaM?: number;
      rainDeltaMm?: number;
      cropStage?: CropStage;
    };

export interface SyntheticDirective {
  action_code: string;
  title_kh: string;
  title_en: string;
  instruction_kh: string;
  instruction_en: string;
}

export interface SyntheticStationSummary {
  stationId: string;
  name: string;
  levelM: number;
  alarmM: number;
  floodM: number;
  /** alarm − level (positive = below alarm) */
  marginToAlarmM: number;
  /** flood − level (positive = below flood stage) */
  marginToFloodM: number;
  delta24hM: number;
  appliedDeltaM: number | null;
  appliedRainDeltaMm: number | null;
}

export interface SyntheticCommuneDialog {
  mode: "replay" | "scenario";
  communeNameKh: string;
  communeNameEn: string;
  province: string | null;
  tier: FloodRiskTier;
  liveTier?: FloodRiskTier;
  score: number;
  leadTimeHours: number | null;
  drivers: string[];
  station: SyntheticStationSummary | null;
  bulletinKh: string;
  bulletinEn: string;
  directives: SyntheticDirective[];
}

const TIER_KH: Record<FloodRiskTier, string> = {
  NORMAL: "សុវត្ថិភាព",
  ADVISORY: "តាមដាន",
  WARNING: "ព្រមាន",
  DANGER: "គ្រោះថ្នាក់",
};

const TIER_DIRECTIVES: Record<FloodRiskTier, SyntheticDirective[]> = {
  DANGER: [
    {
      action_code: "EMERGENCY_HARVEST",
      title_kh: "ប្រមូលផលបន្ទាន់",
      title_en: "Emergency harvest",
      instruction_kh: "ប្រមូលស្រូវដែលទុំភ្លាមៗ ហើយរក្សាទុកនៅកន្លែងខ្ពស់ផុតពីទឹក។",
      instruction_en: "Harvest mature rice now and store it on high ground above flood level.",
    },
    {
      action_code: "MOVE_LIVESTOCK_SEED",
      title_kh: "ផ្លាស់ទីសត្វ និងគ្រាប់ពូជ",
      title_en: "Move livestock and seed",
      instruction_kh: "នាំសត្វពាហនៈ គ្រាប់ពូជ និងជីទៅទីទួលខ្ពស់។",
      instruction_en: "Move livestock, seed stock and fertilizer to raised ground.",
    },
    {
      action_code: "FOLLOW_AUTHORITIES",
      title_kh: "ធ្វើតាមការណែនាំអាជ្ញាធរ",
      title_en: "Follow local authorities",
      instruction_kh: "តាមដានការណែនាំពីអាជ្ញាធរឃុំ និង គ.ក.ន.ក ជានិច្ច។",
      instruction_en: "Follow commune authority and NCDM instructions at all times.",
    },
  ],
  WARNING: [
    {
      action_code: "PREPARE_HARVEST_DRAIN",
      title_kh: "ត្រៀមប្រមូលផល និងបង្ហូរទឹក",
      title_en: "Prepare harvest and drain paddies",
      instruction_kh: "ត្រៀមកម្លាំងពលកម្ម និងម៉ាស៊ីនច្រូត ហើយបើកប្រឡាយបង្ហូរទឹកចេញពីស្រែ។",
      instruction_en: "Line up labour and harvesters, and open drainage channels from paddies.",
    },
    {
      action_code: "PROTECT_INPUTS",
      title_kh: "ការពារជី និងគ្រាប់ពូជ",
      title_en: "Protect inputs",
      instruction_kh: "លើកជី និងគ្រាប់ពូជឱ្យខ្ពស់ផុតពីដី។",
      instruction_en: "Raise fertilizer and seed stock off the ground.",
    },
  ],
  ADVISORY: [
    {
      action_code: "HOLD_FERTILIZER_MONITOR",
      title_kh: "ផ្អាកដាក់ជី និងតាមដានទឹក",
      title_en: "Hold fertilizer and monitor water",
      instruction_kh: "ផ្អាកការដាក់ជី ហើយពិនិត្យកម្ពស់ទឹកទន្លេរៀងរាល់ថ្ងៃ។",
      instruction_en: "Pause fertilizer application and check the river level daily.",
    },
  ],
  NORMAL: [
    {
      action_code: "ROUTINE_FARMING",
      title_kh: "បន្តការងារកសិកម្មធម្មតា",
      title_en: "Continue routine farming",
      instruction_kh: "កម្រិតទឹកស្ថិតក្នុងកម្រិតធម្មតា។ បន្តការងារស្រែតាមផែនការ។",
      instruction_en: "Water levels are within normal range. Continue field work as planned.",
    },
  ],
};

const CROP_STAGE_DIRECTIVES: Record<CropStage, SyntheticDirective> = {
  RIPENING: {
    action_code: "CROP_RIPENING_HARVEST_FIRST",
    title_kh: "ស្រូវកំពុងទុំ៖ ប្រមូលផលមុន",
    title_en: "Ripening crop: harvest first",
    instruction_kh: "ស្រូវកំពុងទុំ — ផ្តល់អាទិភាពប្រមូលផលស្រែដែលទាបជាងគេមុនទឹកឡើង។",
    instruction_en: "Crop is ripening — prioritise harvesting the lowest-lying fields before water rises.",
  },
  FLOWERING: {
    action_code: "CROP_FLOWERING_DRAIN",
    title_kh: "ស្រូវកំពុងចេញផ្កា៖ រក្សាប្រព័ន្ធបង្ហូរទឹក",
    title_en: "Flowering crop: keep fields drained",
    instruction_kh: "ស្រូវកំពុងចេញផ្កា — សម្អាតប្រឡាយបង្ហូរ ដើម្បីកុំឱ្យទឹកលិចដើមស្រូវយូរ។",
    instruction_en: "Crop is flowering — clear drainage so plants are not submerged for long.",
  },
  VEGETATIVE: {
    action_code: "CROP_VEGETATIVE_BUND",
    title_kh: "ស្រូវកំពុងលូតលាស់៖ ពង្រឹងភ្លឺស្រែ",
    title_en: "Vegetative crop: reinforce bunds",
    instruction_kh: "ពង្រឹងភ្លឺស្រែ និងត្រៀមបង្ហូរទឹកចេញ ដើម្បីការពារដើមស្រូវ។",
    instruction_en: "Reinforce field bunds and prepare to drain water to protect plants.",
  },
  TILLERING: {
    action_code: "CROP_TILLERING_DELAY",
    title_kh: "ស្រូវកំពុងបែកគុម្ព៖ ពន្យារការស្ទូងបន្ថែម",
    title_en: "Tillering crop: delay new planting",
    instruction_kh: "ពន្យារការស្ទូង ឬសាបព្រួសបន្ថែម រហូតដល់កម្រិតទឹកថយចុះ។",
    instruction_en: "Delay further transplanting or sowing until water levels recede.",
  },
};

function signed(value: number, digits: number): string {
  const r = round(value, digits);
  return `${r > 0 ? "+" : ""}${r.toFixed(digits)}`;
}

function buildStationSummary(ctx: AssessmentDialogContext): SyntheticStationSummary | null {
  const s = ctx.station;
  if (!s) return null;
  const isScenario = ctx.mode === "scenario";
  const appliedDeltaM = isScenario && ctx.stationDeltaM != null ? ctx.stationDeltaM : null;
  const appliedRainDeltaMm = isScenario && ctx.rainDeltaMm != null ? ctx.rainDeltaMm : null;
  return {
    stationId: s.station_id,
    name: s.name,
    levelM: round(s.level_m, 2),
    alarmM: s.alarm_stage_m,
    floodM: s.flood_stage_m,
    marginToAlarmM: round(s.alarm_stage_m - s.level_m, 2),
    marginToFloodM: round(s.flood_stage_m - s.level_m, 2),
    delta24hM: round(s.rate_of_rise_m_per_hr * 24, 2),
    appliedDeltaM,
    appliedRainDeltaMm,
  };
}

function gaugeSentences(st: SyntheticStationSummary, mode: "replay" | "scenario"): {
  en: string;
  kh: string;
} {
  const level = st.levelM.toFixed(2);
  const alarm = st.alarmM.toFixed(2);
  const flood = st.floodM.toFixed(2);
  const aboveAlarm = st.marginToAlarmM < 0;
  const aboveFlood = st.marginToFloodM < 0;
  const marginAlarm = Math.abs(st.marginToAlarmM).toFixed(2);
  const prefixEn = mode === "scenario" ? "simulated " : "";
  const prefixKh = mode === "scenario" ? "ក្លែងធ្វើ " : "";

  const posEn = aboveFlood
    ? `${Math.abs(st.marginToFloodM).toFixed(2)} m above the flood stage (${flood} m)`
    : aboveAlarm
      ? `${marginAlarm} m above the alarm stage (${alarm} m), flood stage ${flood} m`
      : `${marginAlarm} m below the alarm stage (${alarm} m), flood stage ${flood} m`;
  const posKh = aboveFlood
    ? `លើសកម្រិតទឹកជំនន់ (${flood} ម៉ែត្រ) ${Math.abs(st.marginToFloodM).toFixed(2)} ម៉ែត្រ`
    : aboveAlarm
      ? `លើសកម្រិតប្រុងប្រយ័ត្ន (${alarm} ម៉ែត្រ) ${marginAlarm} ម៉ែត្រ កម្រិតទឹកជំនន់ ${flood} ម៉ែត្រ`
      : `ទាបជាងកម្រិតប្រុងប្រយ័ត្ន (${alarm} ម៉ែត្រ) ${marginAlarm} ម៉ែត្រ កម្រិតទឹកជំនន់ ${flood} ម៉ែត្រ`;

  let en = `Gauge ${st.name}: ${prefixEn}level ${level} m, ${posEn}.`;
  let kh = `ស្ថានីយ ${st.name}៖ កម្ពស់ទឹក${prefixKh}${level} ម៉ែត្រ ${posKh}។`;

  if (mode === "replay") {
    en += ` 24-hour change: ${signed(st.delta24hM, 2)} m.`;
    kh += ` ការប្រែប្រួលក្នុង ២៤ ម៉ោង៖ ${signed(st.delta24hM, 2)} ម៉ែត្រ។`;
  } else if (st.appliedDeltaM != null) {
    en += ` Scenario applied ${signed(st.appliedDeltaM, 2)} m to this gauge.`;
    kh += ` សេណារីយ៉ូបានបន្ថែម ${signed(st.appliedDeltaM, 2)} ម៉ែត្រ លើស្ថានីយនេះ។`;
  }
  return { en, kh };
}

/**
 * Deterministic bilingual bulletin + directives for a replayed or simulated commune.
 * Grounded only in the provided row/station numbers; never calls the live API.
 */
export function buildSyntheticCommuneDialog(ctx: AssessmentDialogContext): SyntheticCommuneDialog {
  const { row, liveRow } = ctx;
  const station = buildStationSummary(ctx);
  const tierEn = row.tier;
  const tierKh = TIER_KH[row.tier];
  const province = row.province;
  const placeEn = province
    ? `${row.commune_name_en} commune, ${province} province`
    : `${row.commune_name_en} commune`;
  const placeKh = province
    ? `ឃុំ${row.commune_name_kh} ខេត្ត${province}`
    : `ឃុំ${row.commune_name_kh}`;

  const en: string[] = [];
  const kh: string[] = [];

  if (ctx.mode === "replay") {
    en.push(`2026 flood replay · ${ctx.dateLabel} (${ctx.dateIso}).`);
    kh.push(`ការចាក់បញ្ចាំងឡើងវិញទឹកជំនន់ឆ្នាំ ២០២៦ · ${ctx.dateLabel} (${ctx.dateIso})។`);
    en.push(`${placeEn}: ${tierEn} risk (score ${row.score}/100).`);
    kh.push(`${placeKh}៖ កម្រិតហានិភ័យ ${tierKh} (ពិន្ទុ ${row.score}/100)។`);
  } else {
    en.push("What-if scenario (simulated, not an observed reading).");
    kh.push("សេណារីយ៉ូ «ចុះបើ» (ការក្លែងធ្វើ មិនមែនការវាស់វែងជាក់ស្តែងទេ)។");
    const shiftEn =
      liveRow && liveRow.tier !== row.tier ? ` Live tier today: ${liveRow.tier} → simulated ${tierEn}.` : "";
    const shiftKh =
      liveRow && liveRow.tier !== row.tier
        ? ` កម្រិតបច្ចុប្បន្ន៖ ${TIER_KH[liveRow.tier]} → ក្លែងធ្វើ ${tierKh}។`
        : "";
    en.push(`${placeEn}: simulated ${tierEn} risk (score ${row.score}/100).${shiftEn}`);
    kh.push(`${placeKh}៖ ហានិភ័យក្លែងធ្វើ ${tierKh} (ពិន្ទុ ${row.score}/100)។${shiftKh}`);
  }

  if (station) {
    const g = gaugeSentences(station, ctx.mode);
    en.push(g.en);
    kh.push(g.kh);
  }

  if (ctx.mode === "scenario" && ctx.rainDeltaMm != null && ctx.rainDeltaMm !== 0) {
    const where = province ?? row.commune_name_en;
    en.push(`Scenario rainfall: ${signed(ctx.rainDeltaMm, 0)} mm applied to ${where}.`);
    kh.push(`ទឹកភ្លៀងក្នុងសេណារីយ៉ូ៖ ${signed(ctx.rainDeltaMm, 0)} មីលីម៉ែត្រ សម្រាប់ ${province ?? row.commune_name_kh}។`);
  }

  if (row.drivers.length > 0) {
    en.push(`Drivers: ${row.drivers.join(", ")}.`);
    kh.push(`កត្តាជំរុញ៖ ${row.drivers.join(", ")}។`);
  }

  if (ctx.mode === "replay") {
    en.push(
      "This is a historical replay of recorded 2026 river stages using deterministic risk rules; it contains no rainfall or forecast figures.",
    );
    kh.push(
      "នេះជាការចាក់បញ្ចាំងឡើងវិញនូវកម្ពស់ទឹកទន្លេដែលបានកត់ត្រាក្នុងឆ្នាំ ២០២៦ ដោយប្រើច្បាប់ហានិភ័យកំណត់ជាមុន ហើយមិនមានតួលេខទឹកភ្លៀង ឬការព្យាករណ៍ទេ។",
    );
  } else {
    en.push("Simulated with deterministic risk rules from today's live readings plus the deltas above.");
    kh.push("ក្លែងធ្វើដោយច្បាប់ហានិភ័យកំណត់ជាមុន ពីទិន្នន័យបច្ចុប្បន្ន បូកនឹងការប្រែប្រួលខាងលើ។");
  }

  const directives = [...TIER_DIRECTIVES[row.tier]];
  if (ctx.mode === "scenario" && ctx.cropStage && row.tier !== "NORMAL") {
    directives.push(CROP_STAGE_DIRECTIVES[ctx.cropStage]);
  }

  return {
    mode: ctx.mode,
    communeNameKh: row.commune_name_kh,
    communeNameEn: row.commune_name_en,
    province,
    tier: row.tier,
    liveTier: liveRow?.tier,
    score: row.score,
    leadTimeHours: row.lead_time_hours,
    drivers: [...row.drivers],
    station,
    bulletinKh: kh.join(" "),
    bulletinEn: en.join(" "),
    directives,
  };
}
