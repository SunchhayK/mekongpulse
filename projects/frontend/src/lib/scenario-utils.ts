// Pure helpers for the what-if scenario toolbar.

import type { FloodRiskTier, ScenarioRequest, ScenarioResult } from "@/lib/api";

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
