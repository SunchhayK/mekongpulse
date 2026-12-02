// Pure helpers for the what-if scenario toolbar.

import type {
  AdvisorScenarioPayload,
  FloodRiskTier,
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
] as const;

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

function clamp(value: number, max: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(Math.max(value, 0), max);
}

/** Builds the request body; zero or empty deltas are omitted. */
export function buildScenarioRequest(input: {
  stationId: string | null;
  stationDeltaM: number;
  province: string | null;
  rainDeltaMm: number;
}): ScenarioRequest {
  const stationDelta = clamp(input.stationDeltaM, STATION_DELTA_MAX_M);
  const rainDelta = clamp(input.rainDeltaMm, RAIN_DELTA_MAX_MM);
  return {
    station_deltas_m: input.stationId && stationDelta > 0 ? { [input.stationId]: stationDelta } : {},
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

const STATION_ID_PATTERN = /^[A-Za-z0-9_-]{1,32}$/;

/** Map URL for a scenario; the query is the fallback when sessionStorage is not shared (new tab). */
export function buildScenarioMapHref(req: ScenarioRequest): string {
  const params = new URLSearchParams({ mode: "scenario" });
  const [station] = Object.entries(req.station_deltas_m ?? {});
  if (station) {
    params.set("station", station[0]);
    params.set("delta", String(station[1]));
  }
  const [province] = Object.entries(req.province_rain_deltas_mm ?? {});
  if (province) {
    params.set("province", province[0]);
    params.set("rain", String(province[1]));
  }
  return `/?${params.toString()}`;
}

function isEmptyRequest(req: ScenarioRequest): boolean {
  return (
    Object.keys(req.station_deltas_m).length === 0 &&
    Object.keys(req.province_rain_deltas_mm).length === 0
  );
}

/** Parses `?mode=scenario&station=&delta=&province=&rain=`; unknown or invalid values are dropped. */
export function parseScenarioQuery(search: string): {
  modeScenario: boolean;
  request: ScenarioRequest | null;
} {
  const params = new URLSearchParams(search);
  const modeScenario = params.get("mode") === "scenario";
  if (!modeScenario) return { modeScenario, request: null };
  const station = params.get("station");
  const province = params.get("province");
  const request = buildScenarioRequest({
    stationId: station && STATION_ID_PATTERN.test(station) ? station : null,
    stationDeltaM: Number(params.get("delta") ?? 0),
    province:
      province && (SCENARIO_PROVINCES as readonly string[]).includes(province) ? province : null,
    rainDeltaMm: Number(params.get("rain") ?? 0),
  });
  return { modeScenario, request: isEmptyRequest(request) ? null : request };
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
