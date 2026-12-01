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
