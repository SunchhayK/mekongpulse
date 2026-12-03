import type { TelemetryCoverage } from "./api";

export interface OfflineGaugeSummary {
  stationNames: string;
  withheldCommunes: number;
}

/** Offline-gauge pill content, or null when every gauge is reporting. */
export function offlineGaugeSummary(
  coverage: TelemetryCoverage | null,
): OfflineGaugeSummary | null {
  if (!coverage || coverage.offline_stations.length === 0) return null;
  const unscored = coverage.offline_stations.filter((station) => station.has_reading !== true);
  const stationsToShow = unscored.length > 0 ? unscored : coverage.offline_stations;
  const withheldCommunes =
    typeof coverage.withheld_communes === "number"
      ? Math.max(0, coverage.withheld_communes)
      : Math.max(0, coverage.total_communes - coverage.scored_communes);
  return {
    stationNames: stationsToShow.map((station) => station.name).join(", "),
    withheldCommunes,
  };
}
