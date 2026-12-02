// Pure helpers for the what-if scenario toolbar.

import type {
  AdvisorScenarioPayload,
  CommuneRiskRow,
  FloodRiskTier,
  ScenarioMapRow,
  ScenarioRequest,
  ScenarioResult,
} from "@/lib/api";

export interface ScenarioPreset {
  id: "stungTrengKandal" | "kratiePreyVeng";
  stationId: string;
  stationDeltaM: number;
  province: string;
  rainDeltaMm: number;
}

export const SCENARIO_PRESETS: ScenarioPreset[] = [
  { id: "stungTrengKandal", stationId: "014501", stationDeltaM: 1.2, province: "Kandal", rainDeltaMm: 90 },
  { id: "kratiePreyVeng", stationId: "014901", stationDeltaM: 2.5, province: "Prey Veng", rainDeltaMm: 80 },
];

export const SCENARIO_PROVINCES = [
  "Kandal",
  "Prey Veng",
  "Kampong Cham",
  "Takeo",
  "Kratie",
  "Stung Treng",
  "Kampong Chhnang",
  "Tboung Khmum",
  "Banteay Meanchey",
  "Battambang",
  "Kampong Speu",
  "Kampong Thom",
  "Kampot",
  "Kep",
  "Koh Kong",
  "Mondul Kiri",
  "Otdar Meanchey",
  "Pailin",
  "Phnom Penh",
  "Preah Vihear",
  "Pursat",
  "Ratanak Kiri",
  "Siemreap",
  "Sihanoukville",
  "Svay Rieng",
] as const;

/** Lower-cased lookup to the canonical gazetteer spelling, plus common URL variants. */
const PROVINCE_LOOKUP = new Map<string, string>([
  ...SCENARIO_PROVINCES.map((name) => [name.toLowerCase(), name] as [string, string]),
  ["siem reap", "Siemreap"],
]);

function canonicalProvince(name: string): string | null {
  return PROVINCE_LOOKUP.get(name.trim().replace(/\s+/g, " ").toLowerCase()) ?? null;
}

/** Used when live telemetry has not loaded yet. */
export const FALLBACK_STATIONS: { station_id: string; name: string }[] = [
  { station_id: "014501", name: "Stung Treng" },
  { station_id: "014901", name: "Kratie" },
  { station_id: "019802", name: "Kompong Cham" },
  { station_id: "019806", name: "Neak Luong" },
  { station_id: "033401", name: "Chaktomuk" },
];

export const STATION_DELTA_MAX_M = 6;
export const RAIN_DELTA_MAX_MM = 250;

/** Backend bounds (routers/scenarios.py); shared URLs and chat scenarios may use the full range. */
export const URL_STATION_DELTA_MIN_M = -5;
export const URL_STATION_DELTA_MAX_M = 10;
export const URL_RAIN_DELTA_MAX_MM = 500;
const URL_MAX_STATIONS = 15;
const URL_MAX_PROVINCES = 25;

function clamp(value: number, max: number, min = 0): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(Math.max(value, min), max);
}

/** Builds the request body; zero or empty deltas are omitted. */
export function buildScenarioRequest(input: {
  stationId: string | null;
  stationDeltaM: number;
  province: string | null;
  rainDeltaMm: number;
}): ScenarioRequest {
  const stationDelta = clamp(input.stationDeltaM, STATION_DELTA_MAX_M, URL_STATION_DELTA_MIN_M);
  const rainDelta = clamp(input.rainDeltaMm, RAIN_DELTA_MAX_MM);
  return {
    station_deltas_m: input.stationId && stationDelta !== 0 ? { [input.stationId]: stationDelta } : {},
    province_rain_deltas_mm: input.province && rainDelta > 0 ? { [input.province]: rainDelta } : {},
  };
}

export function presetRequest(preset: ScenarioPreset): ScenarioRequest {
  return buildScenarioRequest({
    stationId: preset.stationId,
    stationDeltaM: preset.stationDeltaM,
    province: preset.province,
    rainDeltaMm: preset.rainDeltaMm,
  });
}

const DELTA_TIERS: FloodRiskTier[] = ["DANGER", "WARNING", "ADVISORY", "NORMAL"];

export function tierDeltas(
  result: Pick<ScenarioResult, "baseline_counts" | "scenario_counts">,
): { tier: FloodRiskTier; baseline: number; scenario: number }[] {
  return DELTA_TIERS.map((tier) => ({
    tier,
    baseline: result.baseline_counts[tier] ?? 0,
    scenario: result.scenario_counts[tier] ?? 0,
  }));
}

/* --- Chat → What-If map handoff ------------------------------------------- */

export const PENDING_SCENARIO_STORAGE_KEY = "mekongpulse.pending_scenario.v1";
const PENDING_SCENARIO_MAX_AGE_MS = 10 * 60 * 1000;

function sessionStore(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.sessionStorage;
  } catch {
    return null;
  }
}

export function savePendingScenario(payload: AdvisorScenarioPayload, now = Date.now()): void {
  try {
    sessionStore()?.setItem(
      PENDING_SCENARIO_STORAGE_KEY,
      JSON.stringify({ request: payload.request, result: payload.result, createdAt: now }),
    );
  } catch {
    // Storage full or blocked: the map URL still carries the parameters.
  }
}

/** Reads and removes the pending scenario; null when absent, malformed or older than 10 min. */
export function consumePendingScenario(now = Date.now()): AdvisorScenarioPayload | null {
  const store = sessionStore();
  if (!store) return null;
  try {
    const raw = store.getItem(PENDING_SCENARIO_STORAGE_KEY);
    store.removeItem(PENDING_SCENARIO_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<AdvisorScenarioPayload & { createdAt: number }>;
    const age = now - Number(parsed.createdAt);
    if (!Number.isFinite(age) || age < 0 || age > PENDING_SCENARIO_MAX_AGE_MS) return null;
    if (!parsed.request || typeof parsed.request !== "object") return null;
    const result = parsed.result;
    if (!result || typeof result !== "object" || !Array.isArray(result.scenario_risks)) return null;
    if (result.scenario_risks.length === 0) return null;
    return { request: parsed.request, result };
  } catch {
    return null;
  }
}

/**
 * Adapts slim scenario rows for the map/list, which expect full `CommuneRiskRow`s.
 * Live rows (same commune) supply reason/drivers/updated_at; otherwise neutral defaults.
 */
export function scenarioRowsToRiskRows(
  rows: ScenarioMapRow[],
  liveRows: CommuneRiskRow[],
): CommuneRiskRow[] {
  const live = new Map(liveRows.map((row) => [row.commune_code, row]));
  return rows.map((row) => {
    const base = live.get(row.commune_code);
    const extra = row as Partial<CommuneRiskRow>;
    return {
      ...row,
      reason: extra.reason ?? base?.reason ?? "NONE",
      drivers: extra.drivers ?? base?.drivers ?? [],
      updated_at: extra.updated_at ?? base?.updated_at ?? "",
    };
  });
}

const STATION_ID_PATTERN = /^[A-Za-z0-9_-]{1,32}$/;

/**
 * Map URL for a scenario; the query is the fallback when sessionStorage is not shared (new tab).
 * Every override is kept as a repeated `s=<station>:<m>` / `p=<province>:<mm>` param.
 */
export function buildScenarioMapHref(req: ScenarioRequest): string {
  const params = new URLSearchParams({ mode: "scenario" });
  for (const [id, delta] of Object.entries(req.station_deltas_m ?? {})) {
    params.append("s", `${id}:${delta}`);
  }
  for (const [name, delta] of Object.entries(req.province_rain_deltas_mm ?? {})) {
    params.append("p", `${name}:${delta}`);
  }
  return `/?${params.toString()}`;
}

function clampRange(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

/** Splits `key:value` at the last colon; null when malformed. */
function splitPair(raw: string): [string, number] | null {
  const idx = raw.lastIndexOf(":");
  if (idx <= 0) return null;
  const value = raw.slice(idx + 1).trim();
  if (value === "") return null;
  return [raw.slice(0, idx), Number(value)];
}

/**
 * Parses `?mode=scenario&s=<id>:<m>&p=<province>:<mm>` (repeatable) plus the legacy
 * `station=&delta=&province=&rain=` form. Invalid ids/provinces and non-numeric deltas
 * are dropped, deltas are clamped to the backend bounds, and zero deltas are omitted.
 */
export function parseScenarioQuery(search: string): {
  modeScenario: boolean;
  request: ScenarioRequest | null;
} {
  const params = new URLSearchParams(search);
  const modeScenario = params.get("mode") === "scenario";
  if (!modeScenario) return { modeScenario, request: null };

  const stationPairs = params.getAll("s").map(splitPair);
  const legacyStation = params.get("station");
  if (legacyStation !== null) stationPairs.push([legacyStation, Number(params.get("delta") ?? NaN)]);
  const provincePairs = params.getAll("p").map(splitPair);
  const legacyProvince = params.get("province");
  if (legacyProvince !== null) provincePairs.push([legacyProvince, Number(params.get("rain") ?? NaN)]);

  const stations: Record<string, number> = {};
  for (const pair of stationPairs) {
    if (!pair || Object.keys(stations).length >= URL_MAX_STATIONS) continue;
    const [id, delta] = pair;
    if (!STATION_ID_PATTERN.test(id) || !Number.isFinite(delta) || id in stations) continue;
    const value = clampRange(delta, URL_STATION_DELTA_MIN_M, URL_STATION_DELTA_MAX_M);
    if (value !== 0) stations[id] = value;
  }
  const provinces: Record<string, number> = {};
  for (const pair of provincePairs) {
    if (!pair || Object.keys(provinces).length >= URL_MAX_PROVINCES) continue;
    const name = canonicalProvince(pair[0]);
    const delta = pair[1];
    if (name === null || !Number.isFinite(delta) || name in provinces) continue;
    const value = clampRange(delta, 0, URL_RAIN_DELTA_MAX_MM);
    if (value !== 0) provinces[name] = value;
  }

  const empty = Object.keys(stations).length === 0 && Object.keys(provinces).length === 0;
  return {
    modeScenario,
    request: empty ? null : { station_deltas_m: stations, province_rain_deltas_mm: provinces },
  };
}

const AUDIO_TIMING_MAX_S = 60;

/**
 * Seconds between the text post and the voice note, formatted for a chip.
 * Null when there is no plausible timing (missing, unparseable, <= 0 or > 60 s).
 */
export function formatAudioDeliverySeconds(
  publishedAt?: string | null,
  audioSentAt?: string | null,
): string | null {
  if (!publishedAt || !audioSentAt) return null;
  const elapsed = (Date.parse(audioSentAt) - Date.parse(publishedAt)) / 1000;
  if (!Number.isFinite(elapsed) || elapsed <= 0 || elapsed > AUDIO_TIMING_MAX_S) return null;
  return elapsed < 1 ? elapsed.toFixed(2) : elapsed.toFixed(1);
}
