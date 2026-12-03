import type { SatelliteAgreement, SatelliteOpinion } from "./api";

export type OpinionTone = "ok" | "alert" | "info" | "muted";

const TONES: Record<SatelliteAgreement, OpinionTone> = {
  consistent: "ok",
  more_water_than_predicted: "alert",
  less_water_than_predicted: "info",
  inconclusive: "muted",
};

export function agreementTone(agreement: SatelliteAgreement): OpinionTone {
  return TONES[agreement];
}

/** Both summaries, the viewer's language first. */
export function localizedSummaries(
  opinion: SatelliteOpinion,
  locale: string,
): { lang: "km" | "en"; text: string }[] {
  const km = { lang: "km" as const, text: opinion.observed_change_summary_kh };
  const en = { lang: "en" as const, text: opinion.observed_change_summary_en };
  return locale === "km" ? [km, en] : [en, km];
}

export interface VisualReadout {
  extent: string | null;
  newWaterBand: string | null;
  quadrants: string[];
}

/** Gemini's blind visual readings, or null when it reported none. */
export function visualReadout(opinion: SatelliteOpinion): VisualReadout | null {
  const quadrants = opinion.visual_change_quadrants ?? [];
  const extent = opinion.visual_flood_extent ?? null;
  if (!extent && quadrants.length === 0) return null;
  const band = opinion.estimated_new_water_band;
  return {
    extent,
    newWaterBand: band && band !== "unknown" ? band : null,
    quadrants,
  };
}
