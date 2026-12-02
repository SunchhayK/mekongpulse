"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import {
  api,
  ApiError,
  type ScenarioRequest,
  type ScenarioResult,
  type StationTelemetry,
} from "@/lib/api";
import { formatNumber, TIER_META } from "@/lib/design";
import {
  buildScenarioRequest,
  FALLBACK_STATIONS,
  presetRequest,
  RAIN_DELTA_MAX_MM,
  SCENARIO_PRESETS,
  SCENARIO_PROVINCES,
  STATION_DELTA_MAX_M,
  tierDeltas,
  URL_STATION_DELTA_MIN_M,
} from "@/lib/scenario-utils";

export interface ScenarioToolbarProps {
  stations: StationTelemetry[];
  result: ScenarioResult | null;
  onResult: (result: ScenarioResult | null) => void;
  onSelectCommune: (communeCode: string) => void;
  /** Pre-fills the inputs, e.g. from an assistant scenario or a shared map URL. */
  initialRequest?: ScenarioRequest | null;
  /** Runs `initialRequest` once on arrival (shared-URL fallback), with the toolbar's busy/error UI. */
  autoRun?: boolean;
}

export function ScenarioToolbar({
  stations,
  result,
  onResult,
  onSelectCommune,
  initialRequest,
  autoRun = false,
}: ScenarioToolbarProps) {
  const t = useTranslations("Scenario");
  const tierT = useTranslations("Tier");
  const locale = useLocale();
  const ids = useId();
  const stationOptions = stations.length > 0 ? stations : FALLBACK_STATIONS;
  const [stationId, setStationId] = useState<string>(stationOptions[0]?.station_id ?? "014501");
  const [stationDelta, setStationDelta] = useState("1.0");
  const [province, setProvince] = useState<string>(SCENARIO_PROVINCES[0]);
  const [rainDelta, setRainDelta] = useState("50");
  const [running, setRunning] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeTag, setActiveTag] = useState<string | null>(null);
  const autoRanRef = useRef<ScenarioRequest | null>(null);

  // Inputs show the first station and province override; an auto-run still sends them all.
  useEffect(() => {
    if (!initialRequest) return;
    const [station] = Object.entries(initialRequest.station_deltas_m ?? {});
    const [rain] = Object.entries(initialRequest.province_rain_deltas_mm ?? {});
    if (station) setStationId(station[0]);
    setStationDelta(
      station
        ? String(Math.min(Math.max(station[1], URL_STATION_DELTA_MIN_M), STATION_DELTA_MAX_M))
        : "0",
    );
    if (rain && (SCENARIO_PROVINCES as readonly string[]).includes(rain[0])) setProvince(rain[0]);
    setRainDelta(rain ? String(Math.min(Math.max(rain[1], 0), RAIN_DELTA_MAX_MM)) : "0");
    if (autoRun && autoRanRef.current !== initialRequest) {
      autoRanRef.current = initialRequest;
      void run("custom", initialRequest);
    }
    // Only a new request should hydrate/run; `run` is recreated every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialRequest]);

  async function run(key: string, body: ScenarioRequest) {
    if (running) return;
    setRunning(key);
    setError(null);
    setActiveTag(null);
    try {
      onResult(await api.simulateScenario(body));
    } catch (err) {
      const status = err instanceof ApiError ? err.status : null;
      setError(
        status === 429 ? t("rateLimited") : status === 422 ? t("invalidRequest") : t("runFailed"),
      );
    } finally {
      setRunning(null);
    }
  }

  function reset() {
    setError(null);
    setActiveTag(null);
    onResult(null);
  }

  const taggedEscalations =
    result && activeTag
      ? result.top_escalations.filter((row) => row.provenance.includes(activeTag))
      : [];

  return (
    <div className="replay-toolbar scenario-toolbar" role="region" aria-label={t("controlsAria")}>
      <div className="scenario-presets" role="group" aria-label={t("presetsAria")}>
        <span className="label-small muted">{t("presets")}</span>
        {SCENARIO_PRESETS.map((preset) => (
          <button
            key={preset.id}
            type="button"
            className="replay-jump-btn label-small"
            disabled={running !== null}
            aria-busy={running === preset.id}
            onClick={() => void run(preset.id, presetRequest(preset))}
          >
            {t(`preset.${preset.id}`)}
          </button>
        ))}
      </div>

      <form
        className="scenario-form"
        onSubmit={(event) => {
          event.preventDefault();
          void run(
            "custom",
            buildScenarioRequest({
              stationId,
              stationDeltaM: Number(stationDelta),
              province,
              rainDeltaMm: Number(rainDelta),
            }),
          );
        }}
      >
        <label className="scenario-field">
          <span className="label-small muted">{t("station")}</span>
          <select
            className="scenario-input"
            value={stationId}
            onChange={(event) => setStationId(event.target.value)}
          >
            {stationOptions.map((station) => (
              <option key={station.station_id} value={station.station_id}>
                {station.name} ({station.station_id})
              </option>
            ))}
          </select>
        </label>
        <label className="scenario-field scenario-field--narrow">
          <span className="label-small muted">{t("stationDelta")}</span>
          <input
            className="scenario-input mono"
            type="number"
            min={URL_STATION_DELTA_MIN_M}
            max={STATION_DELTA_MAX_M}
            step={0.1}
            value={stationDelta}
            onChange={(event) => setStationDelta(event.target.value)}
          />
        </label>
        <label className="scenario-field">
          <span className="label-small muted">{t("province")}</span>
          <select
            className="scenario-input"
            value={province}
            onChange={(event) => setProvince(event.target.value)}
          >
            {SCENARIO_PROVINCES.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label className="scenario-field scenario-field--narrow">
          <span className="label-small muted">{t("rainDelta")}</span>
          <input
            className="scenario-input mono"
            type="number"
            min={0}
            max={RAIN_DELTA_MAX_MM}
            step={10}
            value={rainDelta}
            onChange={(event) => setRainDelta(event.target.value)}
          />
        </label>
        <div className="scenario-buttons">
          <button
            type="submit"
            className="replay-play-btn label-small"
            disabled={running !== null}
            aria-busy={running === "custom"}
          >
            {running ? t("running") : t("run")}
          </button>
          <button
            type="button"
            className="replay-jump-btn label-small"
            onClick={reset}
            disabled={running !== null || (!result && !error)}
          >
            {t("reset")}
          </button>
        </div>
      </form>

      {error && (
        <p className="replay-status-msg body-small" role="alert">
          {error}
        </p>
      )}

      {result && (
        <div className="scenario-result" role="status" aria-live="polite">
          <p className="scenario-stats body-small">
            <span className="mono">
              {t("stats", {
                communes: formatNumber(result.communes_evaluated, locale),
                ms: result.execution_ms.toFixed(0),
              })}
            </span>
            <strong className="scenario-escalated">
              {t("escalated", { count: result.escalated_count })}
            </strong>
          </p>
          <ul className="scenario-deltas" aria-label={t("deltasAria")}>
            {tierDeltas(result).map(({ tier, baseline, scenario }) => (
              <li key={tier} className="scenario-delta label-small" data-changed={baseline !== scenario}>
                <span className="swatch" style={{ background: TIER_META[tier].color }} aria-hidden="true" />
                <span>{tierT(tier)}</span>
                <span className="mono">
                  {baseline} → {scenario}
                </span>
              </li>
            ))}
          </ul>
          {result.provenance_tags.length > 0 && (
            <div className="provenance-chips" role="group" aria-label={t("provenanceAria")}>
              {result.provenance_tags.map((tag) => (
                <button
                  key={tag}
                  type="button"
                  className="provenance-chip provenance-chip--button label-small mono"
                  aria-pressed={activeTag === tag}
                  onClick={() => setActiveTag((current) => (current === tag ? null : tag))}
                >
                  {tag}
                </button>
              ))}
            </div>
          )}
          {activeTag && (
            <div className="scenario-tagged body-small" id={`${ids}-tagged`}>
              {taggedEscalations.length === 0 ? (
                <span className="muted">{t("tagNone", { tag: activeTag })}</span>
              ) : (
                <ul>
                  {taggedEscalations.map((row) => (
                    <li key={row.commune_code}>
                      <button
                        type="button"
                        className="harvest-name"
                        onClick={() => onSelectCommune(row.commune_code)}
                      >
                        {locale === "km" ? row.commune_name_kh : row.commune_name_en}
                      </button>{" "}
                      <span className="muted">
                        {tierT(row.baseline_tier)} → {tierT(row.scenario_tier)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          <p className="scenario-caption body-small muted">{t("caption")}</p>
        </div>
      )}
    </div>
  );
}
