"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState, type CSSProperties } from "react";
import { useLocale, useTranslations } from "next-intl";
import { AlertLog } from "@/components/AlertLog";
import { AssessmentDialog } from "@/components/AssessmentDialog";
import { BasinMap, type ReplayOverlayMeta } from "@/components/BasinMap";
import { BottomNav } from "@/components/BottomNav";
import { CommuneSearch } from "@/components/CommuneSearch";
import { HarvestTriageCard } from "@/components/HarvestTriageCard";
import { HydrographChart, type HydroObservation } from "@/components/HydrographChart";
import { BrandMark, RefreshIcon } from "@/components/icons";
import { LanguageSwitcher } from "@/components/LanguageSwitcher";
import { RiskList } from "@/components/RiskList";
import { ScenarioToolbar } from "@/components/ScenarioToolbar";
import { stationTier } from "@/components/StationMetricCard";
import { StatusSummary } from "@/components/StatusSummary";
import { Link } from "@/i18n/navigation";
import {
  api,
  type CommuneRiskRow,
  type FloodRiskTier,
  type HydroForecastPoint,
  type HydroPoint,
  type ScenarioRequest,
  type ScenarioResult,
  type StationTelemetry,
} from "@/lib/api";
import {
  formatDateTime,
  formatNumber,
  TIER_META,
} from "@/lib/design";
import {
  buildReplayCommuneRows,
  buildReplayStations,
  defaultReplayDayIndex,
  formatReplayDate,
  formatReplayShortDate,
  REPLAY_QUICK_JUMPS,
  summarizeReplayDay,
  type ReplayDataset,
} from "@/lib/replay-utils";
import {
  consumePendingScenario,
  parseScenarioQuery,
  scenarioRowsToRiskRows,
} from "@/lib/scenario-utils";

const REFRESH_MS = 15 * 60 * 1000;
const MANUAL_REFRESH_MIN_MS = 350;
const REPLAY_STEP_MS = 220;
const HERO_TIER_ORDER: FloodRiskTier[] = ["DANGER", "WARNING", "ADVISORY", "NORMAL"];

type RefreshStatus = "idle" | "refreshing" | "done" | "error";
type MapMode = "live" | "replay" | "scenario";

export default function DashboardPage() {
  const t = useTranslations();
  const locale = useLocale();
  const [stations, setStations] = useState<StationTelemetry[]>([]);
  const [riskRows, setRiskRows] = useState<CommuneRiskRow[]>([]);
  const [selectedStationId, setSelectedStationId] = useState<string | null>(null);
  const [points, setPoints] = useState<HydroPoint[]>([]);
  const [forecast, setForecast] = useState<HydroForecastPoint[]>([]);
  const [selectedCommuneCode, setSelectedCommuneCode] = useState<string | null>(null);
  const [tierFilter, setTierFilter] = useState<FloodRiskTier | null>(null);
  const [booting, setBooting] = useState(true);
  const [pointsLoading, setPointsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshStatus, setRefreshStatus] = useState<RefreshStatus>("idle");
  const [refreshTick, setRefreshTick] = useState(0);
  const [mapMode, setMapMode] = useState<MapMode>("live");
  const [replayData, setReplayData] = useState<ReplayDataset | null>(null);
  const [replayLoading, setReplayLoading] = useState(false);
  const [replayError, setReplayError] = useState<string | null>(null);
  const [replayDayIdx, setReplayDayIdx] = useState(0);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [scenarioResult, setScenarioResult] = useState<ScenarioResult | null>(null);
  const [scenarioInitialRequest, setScenarioInitialRequest] = useState<ScenarioRequest | null>(
    null,
  );
  // True when the scenario came only from the URL: the toolbar runs it and owns busy/error UI.
  const [scenarioAutoRun, setScenarioAutoRun] = useState(false);
  const replaySliderId = useId();
  const refreshingRef = useRef(false);
  const resetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
    };
  }, []);

  // Chat → What-If handoff. Read in an effect (not useSearchParams) so the static export
  // needs no Suspense boundary; sessionStorage carries the full result, the URL is the
  // fallback for a new tab or shared link.
  useEffect(() => {
    const { modeScenario, request } = parseScenarioQuery(window.location.search);
    const pending = consumePendingScenario();
    if (!modeScenario) return;
    window.history.replaceState(
      window.history.state,
      "",
      `${window.location.pathname}${window.location.hash}`,
    );
    setMapMode("scenario");
    if (pending) {
      setScenarioResult(pending.result);
      setScenarioInitialRequest(pending.request);
      return;
    }
    if (!request) return;
    setScenarioAutoRun(true);
    setScenarioInitialRequest(request);
  }, []);

  const load = useCallback(
    async (options?: { manual?: boolean }) => {
      if (refreshingRef.current) return;
      refreshingRef.current = true;
      const manual = Boolean(options?.manual);
      if (manual) {
        if (resetTimerRef.current) {
          clearTimeout(resetTimerRef.current);
          resetTimerRef.current = null;
        }
        setRefreshStatus("refreshing");
        setRefreshTick((n) => n + 1);
      }

      try {
        const minSpin = manual
          ? new Promise<void>((resolve) => setTimeout(resolve, MANUAL_REFRESH_MIN_MS))
          : Promise.resolve();
        const [[nextStations, nextRisks]] = await Promise.all([
          Promise.all([api.stations(), api.riskMap()]),
          minSpin,
        ]);
        setStations(nextStations);
        setRiskRows(nextRisks);
        setError(null);
        setSelectedStationId((current) => current ?? nextStations[0]?.station_id ?? null);
        if (manual) {
          setRefreshStatus("done");
          resetTimerRef.current = setTimeout(() => {
            setRefreshStatus("idle");
            resetTimerRef.current = null;
          }, 2000);
        }
      } catch {
        setError(t("TelemetryErrors.unavailable"));
        if (manual) {
          setRefreshStatus("error");
          resetTimerRef.current = setTimeout(() => {
            setRefreshStatus("idle");
            resetTimerRef.current = null;
          }, 2500);
        }
      } finally {
        refreshingRef.current = false;
        setBooting(false);
      }
    },
    [t],
  );

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => {
    if (!selectedStationId) return;
    let cancelled = false;
    setPointsLoading(true);
    api
      .hydrograph(selectedStationId, 168)
      .then((series) => {
        if (!cancelled) {
          setPoints(series.points);
          setForecast(series.forecast ?? []);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setPoints([]);
          setForecast([]);
        }
      })
      .finally(() => {
        if (!cancelled) setPointsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedStationId, refreshTick]);

  useEffect(() => {
    if (mapMode !== "replay" || replayData) return;
    let cancelled = false;
    setReplayLoading(true);
    setReplayError(null);
    fetch("/replay/wet-2026.json")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json() as Promise<ReplayDataset>;
      })
      .then((dataset) => {
        if (cancelled) return;
        setReplayData(dataset);
        setReplayDayIdx(defaultReplayDayIndex(dataset));
      })
      .catch(() => {
        if (!cancelled) setReplayError(t("Replay.loadError"));
      })
      .finally(() => {
        if (!cancelled) setReplayLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [mapMode, replayData, t]);

  useEffect(() => {
    if (mapMode !== "replay" || !replayPlaying || !replayData) return;
    const lastIdx = replayData.dates.length - 1;
    const timer = setInterval(() => {
      setReplayDayIdx((prev) => {
        if (prev >= lastIdx) {
          setReplayPlaying(false);
          return lastIdx;
        }
        return prev + 1;
      });
    }, REPLAY_STEP_MS);
    return () => clearInterval(timer);
  }, [mapMode, replayPlaying, replayData]);

  const replayFrame = useMemo(() => {
    if (mapMode !== "replay" || !replayData) return null;
    const maxIdx = Math.max(0, replayData.dates.length - 1);
    const clampedIdx = Math.min(Math.max(replayDayIdx, 0), maxIdx);
    const { rows, sarFloodedCodes, outcomes } = buildReplayCommuneRows(replayData, clampedIdx);
    const counts = summarizeReplayDay(replayData, clampedIdx);
    const replayStations = buildReplayStations(replayData, clampedIdx, locale);
    const dateIso = replayData.dates[clampedIdx] ?? replayData.meta.window[0];
    const overlay: ReplayOverlayMeta = {
      sarFloodedCodes,
      outcomes,
      counts,
      stations: replayStations,
    };
    return {
      dayIdx: clampedIdx,
      maxIdx,
      dateIso,
      dateLabel: formatReplayDate(dateIso, locale),
      rows,
      overlay,
    };
  }, [mapMode, replayData, replayDayIdx, locale]);

  const handleToggleReplayPlay = useCallback(() => {
    if (!replayData) return;
    setReplayPlaying((playing) => {
      if (playing) return false;
      const lastIdx = replayData.dates.length - 1;
      setReplayDayIdx((current) => (current >= lastIdx ? 0 : current));
      return true;
    });
  }, [replayData]);

  const scenarioRows = useMemo(
    () =>
      mapMode === "scenario" && scenarioResult
        ? scenarioRowsToRiskRows(scenarioResult.scenario_risks, riskRows)
        : null,
    [mapMode, scenarioResult, riskRows],
  );
  const mapRows =
    mapMode === "replay" && replayFrame ? replayFrame.rows : (scenarioRows ?? riskRows);

  const selectedStation =
    stations.find((station) => station.station_id === selectedStationId) ?? null;

  const observations: HydroObservation[] = useMemo(
    () =>
      points.map((point) => ({
        timestamp: point.t,
        waterLevelMeters: point.level_m,
        rainfallMm: point.rain_mm ?? undefined,
      })),
    [points],
  );

  const tierCounts = useMemo(() => {
    const counts: Record<FloodRiskTier, number> = {
      NORMAL: 0,
      ADVISORY: 0,
      WARNING: 0,
      DANGER: 0,
    };
    riskRows.forEach((row) => {
      counts[row.tier] = (counts[row.tier] ?? 0) + 1;
    });
    return counts;
  }, [riskRows]);

  const highestTier: FloodRiskTier = useMemo(() => {
    if (tierCounts.DANGER > 0) return "DANGER";
    if (tierCounts.WARNING > 0) return "WARNING";
    if (tierCounts.ADVISORY > 0) return "ADVISORY";
    return "NORMAL";
  }, [tierCounts]);

  const lastSync = useMemo(() => {
    if (stations.length === 0) return null;
    return stations.reduce(
      (newest, station) =>
        new Date(station.recorded_at) > new Date(newest) ? station.recorded_at : newest,
      stations[0].recorded_at,
    );
  }, [stations]);

  const headline = useMemo(() => {
    if (booting) return t("Hero.reading");
    if (tierCounts.DANGER > 0) return t("Hero.danger", { count: tierCounts.DANGER });
    if (tierCounts.WARNING > 0) return t("Hero.warning", { count: tierCounts.WARNING });
    if (tierCounts.ADVISORY > 0) return t("Hero.advisory", { count: tierCounts.ADVISORY });
    return t("Hero.allClear");
  }, [booting, tierCounts, t]);

  const stationMarginNote = useMemo(() => {
    if (!selectedStation) return null;
    const diff = selectedStation.alarm_stage_m - selectedStation.level_m;
    if (diff < 0) {
      return t("Hydrograph.aboveAlarm", { meters: Math.abs(diff).toFixed(2) });
    }
    return t("Hydrograph.belowAlarm", { meters: diff.toFixed(2) });
  }, [selectedStation, t]);

  const isRefreshing = refreshStatus === "refreshing";
  const refreshLabel = isRefreshing
    ? t("Header.refreshing")
    : refreshStatus === "done"
      ? t("Header.refreshed")
      : t("Header.refresh");

  return (
    <div className="app">
      <header className="top-app-bar">
        <div className="top-app-bar-inner">
          <Link className="brand" href="/">
            <BrandMark />
            <span className="brand-name">MekongPulse</span>
          </Link>
          <div className="spacer" />
          <nav className="primary-nav" aria-label={t("Header.navAria")}>
            <Link className="nav-link label-medium" href="/" aria-current="page">
              {t("Header.floodMap")}
            </Link>
            <Link
              className="nav-link label-medium"
              href={{
                pathname: "/assistant",
                query: selectedCommuneCode ? { code: selectedCommuneCode } : undefined,
              }}
            >
              {t("Header.assistant")}
            </Link>
          </nav>
          <LanguageSwitcher />
        </div>
      </header>

      <section
        className="hero-band"
        id="check"
        data-tier={booting ? undefined : highestTier}
        aria-label={t("Hero.bandAria")}
      >
        <div className="hero-inner">
          <div className="hero-status-row">
            <div className="hero-heading-group">
              <span
                className="hero-status-dot"
                data-tier={booting ? undefined : highestTier}
                aria-hidden="true"
              />
              <h1 className="hero-headline">{headline}</h1>
            </div>
            <div className="hero-meta-row body-small">
              <p className="hero-meta-text">
                {lastSync
                  ? t("Hero.updatedFrom", {
                      time: formatDateTime(lastSync, locale),
                      stations: stations.length,
                    })
                  : t("Hero.awaitingSync")}
              </p>
              <button
                type="button"
                className="btn-link-quiet"
                onClick={() => void load({ manual: true })}
                disabled={isRefreshing}
                aria-busy={isRefreshing}
                data-state={refreshStatus}
                aria-label={t("Header.refreshAria")}
              >
                <RefreshIcon />
                <span>{refreshLabel}</span>
              </button>
              <span className="sr-only" role="status" aria-live="polite">
                {refreshStatus === "refreshing" || refreshStatus === "done"
                  ? refreshLabel
                  : refreshStatus === "error"
                    ? error ?? ""
                    : ""}
              </span>
            </div>
          </div>

          <CommuneSearch onPick={setSelectedCommuneCode} fallbackRows={riskRows} />

          <div
            className="tier-filter-strip"
            role="group"
            aria-label={t("Hero.riskPanelAria")}
          >
            {HERO_TIER_ORDER.map((tier) => {
              const active = tierFilter === tier;
              return (
                <button
                  key={tier}
                  type="button"
                  className="tier-pill label-medium"
                  aria-pressed={active}
                  onClick={() => setTierFilter((prev) => (prev === tier ? null : tier))}
                >
                  <span
                    className="swatch"
                    style={{ background: TIER_META[tier].color }}
                    aria-hidden="true"
                  />
                  <span>{t(`Tier.${tier}`)}</span>
                  <span className="count">{formatNumber(tierCounts[tier] ?? 0, locale)}</span>
                </button>
              );
            })}
          </div>
        </div>
      </section>

      <main className="page-container">
        {error && (
          <div className="notice-banner body-small" role="status">
            <span>{error}</span>
            <button
              type="button"
              className="btn btn--outline btn--compact label-small"
              onClick={() => void load({ manual: true })}
              disabled={isRefreshing}
              aria-busy={isRefreshing}
              data-state={refreshStatus}
            >
              <RefreshIcon />
              <span>{refreshLabel}</span>
            </button>
          </div>
        )}

        <section className="workspace-grid" id="map" aria-label={t("Map.sectionAria")}>
          <div className="surface map-panel">
            <div className="map-panel-head">
              <div className="map-panel-title-group">
                <h2 className="title-medium" style={{ margin: 0 }}>
                  {t("Map.title")}
                </h2>
                <span className="body-small muted">
                  {mapMode === "replay" && replayFrame
                    ? t("Map.replayHint", {
                        count: replayFrame.rows.length,
                        date: replayFrame.dateLabel,
                      })
                    : scenarioRows
                      ? t("Map.scenarioHint", { count: scenarioRows.length })
                      : t("Map.hint", { count: riskRows.length })}
                </span>
              </div>
              <div className="map-mode-switch" role="group" aria-label={t("Map.modeAria")}>
                <button
                  type="button"
                  className="map-mode-btn label-small"
                  aria-pressed={mapMode === "live"}
                  onClick={() => {
                    setReplayPlaying(false);
                    setMapMode("live");
                  }}
                >
                  {t("Map.modeLive")}
                </button>
                <button
                  type="button"
                  className="map-mode-btn label-small"
                  aria-pressed={mapMode === "replay"}
                  onClick={() => setMapMode("replay")}
                >
                  {t("Map.modeReplay")}
                </button>
                <button
                  type="button"
                  className="map-mode-btn label-small"
                  aria-pressed={mapMode === "scenario"}
                  onClick={() => {
                    setReplayPlaying(false);
                    setMapMode("scenario");
                  }}
                >
                  {t("Map.modeScenario")}
                </button>
              </div>
            </div>

            {mapMode === "replay" && (
              <div className="replay-toolbar" role="region" aria-label={t("Replay.controlsAria")}>
                {replayLoading ? (
                  <p className="replay-status-msg body-small" role="status">
                    {t("Replay.loading")}
                  </p>
                ) : replayError ? (
                  <p className="replay-status-msg body-small" role="alert">
                    {replayError}
                  </p>
                ) : replayFrame && replayData ? (
                  <>
                    <div className="replay-toolbar-top">
                      <div className="replay-play-group">
                        <button
                          type="button"
                          className="replay-play-btn label-small"
                          aria-pressed={replayPlaying}
                          aria-label={
                            replayPlaying ? t("Replay.pauseAria") : t("Replay.playAria")
                          }
                          onClick={handleToggleReplayPlay}
                        >
                          <svg
                            width="12"
                            height="12"
                            viewBox="0 0 12 12"
                            fill="currentColor"
                            aria-hidden="true"
                          >
                            {replayPlaying ? (
                              <>
                                <rect x="2" y="1.5" width="3" height="9" rx="0.75" />
                                <rect x="7" y="1.5" width="3" height="9" rx="0.75" />
                              </>
                            ) : (
                              <path d="M2.5 1.5L10.5 6L2.5 10.5V1.5Z" />
                            )}
                          </svg>
                          <span>{replayPlaying ? t("Replay.pause") : t("Replay.play")}</span>
                        </button>
                        <div className="replay-date-readout">
                          <span className="replay-date-value body-medium">
                            {replayFrame.dateLabel}
                          </span>
                          <span className="replay-day-counter label-small">
                            {t("Replay.dayCounter", {
                              current: replayFrame.dayIdx + 1,
                              total: replayData.dates.length,
                            })}
                          </span>
                        </div>
                      </div>
                      <div
                        className="replay-quick-jumps"
                        role="group"
                        aria-label={t("Replay.quickJumpsAria")}
                      >
                        {REPLAY_QUICK_JUMPS.map((jumpDate) => {
                          const jumpIdx = replayData.dates.indexOf(jumpDate);
                          if (jumpIdx < 0) return null;
                          return (
                            <button
                              key={jumpDate}
                              type="button"
                              className="replay-jump-btn label-small"
                              aria-pressed={replayFrame.dateIso === jumpDate}
                              onClick={() => {
                                setReplayPlaying(false);
                                setReplayDayIdx(jumpIdx);
                              }}
                            >
                              {formatReplayShortDate(jumpDate, locale)}
                            </button>
                          );
                        })}
                      </div>
                    </div>

                    <div className="replay-slider-row">
                      <label htmlFor={replaySliderId} className="sr-only">
                        {t("Replay.sliderLabel")}
                      </label>
                      <span className="replay-slider-bound label-small" aria-hidden="true">
                        {formatReplayShortDate(replayData.dates[0], locale)}
                      </span>
                      <input
                        id={replaySliderId}
                        type="range"
                        className="replay-slider"
                        min={0}
                        max={replayFrame.maxIdx}
                        step={1}
                        value={replayFrame.dayIdx}
                        aria-valuetext={replayFrame.dateLabel}
                        style={
                          {
                            "--attr-min": 0,
                            "--attr-max": replayFrame.maxIdx,
                            "--control-value": replayFrame.dayIdx,
                          } as CSSProperties
                        }
                        onChange={(event) => {
                          setReplayPlaying(false);
                          setReplayDayIdx(Number(event.target.value));
                        }}
                      />
                      <span className="replay-slider-bound label-small" aria-hidden="true">
                        {formatReplayShortDate(
                          replayData.dates[replayFrame.maxIdx],
                          locale,
                        )}
                      </span>
                    </div>
                  </>
                ) : null}
              </div>
            )}

            {mapMode === "scenario" && (
              <ScenarioToolbar
                stations={stations}
                result={scenarioResult}
                onResult={(next) => {
                  setScenarioAutoRun(false);
                  setScenarioResult(next);
                }}
                onSelectCommune={setSelectedCommuneCode}
                initialRequest={scenarioInitialRequest}
                autoRun={scenarioAutoRun}
              />
            )}

            <BasinMap
              communes={mapRows}
              stations={stations}
              tierFilter={tierFilter}
              selectedStationId={mapMode === "live" ? (selectedStationId ?? undefined) : undefined}
              onSelectCommune={setSelectedCommuneCode}
              onSelectStation={mapMode === "live" ? setSelectedStationId : undefined}
              replay={mapMode === "replay" && replayFrame ? replayFrame.overlay : null}
            />
          </div>

          <RiskList
            rows={scenarioRows ?? riskRows}
            tierFilter={tierFilter}
            onClearTierFilter={() => setTierFilter(null)}
            onSelect={setSelectedCommuneCode}
          />
        </section>

        {scenarioRows && scenarioResult && (
          <HarvestTriageCard
            items={scenarioResult.harvest_triage}
            onSelectCommune={setSelectedCommuneCode}
          />
        )}

        <hr className="section-divider" />

        <section className="river-section" id="stations" aria-label={t("Stations.title")}>
          <div className="section-header" style={{ marginBottom: 0 }}>
            <h2 className="headline-medium section-title">{t("Stations.title")}</h2>
            <span className="body-small muted">{t("Stations.hint")}</span>
          </div>

          {booting ? (
            <div className="station-strip">
              <div className="shimmer" style={{ width: 140, height: 44 }} />
              <div className="shimmer" style={{ width: 140, height: 44 }} />
              <div className="shimmer" style={{ width: 140, height: 44 }} />
            </div>
          ) : stations.length === 0 ? (
            <p className="empty-state body-small" data-empty="true" style={{ margin: 0 }}>
              {t("Stations.empty")}
            </p>
          ) : (
            <>
              <div className="station-strip" role="group" aria-label={t("Stations.selectorAria")}>
                {stations.map((station) => {
                  const sTier = stationTier(station);
                  return (
                    <button
                      key={station.station_id}
                      type="button"
                      className="station-chip label-medium"
                      aria-pressed={station.station_id === selectedStationId}
                      onClick={() => setSelectedStationId(station.station_id)}
                    >
                      <span
                        className="station-chip-dot"
                        style={{ background: TIER_META[sTier].color }}
                        aria-hidden="true"
                      />
                      <span>{station.name}</span>
                      <span className="chip-level">{station.level_m.toFixed(2)} m</span>
                    </button>
                  );
                })}
              </div>

              <div className="surface surface--padded">
                <div className="hydrograph-header">
                  <div>
                    <h3 className="title-large" style={{ margin: 0 }}>
                      {selectedStation
                        ? `${selectedStation.name} (${selectedStation.river})`
                        : t("Hydrograph.titleFallback")}
                    </h3>
                    {selectedStation && (
                      <p className="body-small muted" style={{ margin: "4px 0 0" }}>
                        {t("Hydrograph.subActive", {
                          alarm: selectedStation.alarm_stage_m.toFixed(2),
                          flood: selectedStation.flood_stage_m.toFixed(2),
                        })}
                        {stationMarginNote ? `, ${stationMarginNote}` : ""}
                      </p>
                    )}
                  </div>
                  {selectedStation && (
                    <span className="station-live">
                      <span className="value">{selectedStation.level_m.toFixed(2)}</span>
                      <span className="muted body-medium">m</span>
                      <span
                        className="rate body-small"
                        data-direction={
                          selectedStation.rate_of_rise_m_per_hr > 0.005
                            ? "rising"
                            : selectedStation.rate_of_rise_m_per_hr < -0.005
                              ? "falling"
                              : "steady"
                        }
                      >
                        {selectedStation.rate_of_rise_m_per_hr > 0.005
                          ? t("Hydrograph.trendRising")
                          : selectedStation.rate_of_rise_m_per_hr < -0.005
                            ? t("Hydrograph.trendFalling")
                            : t("Hydrograph.trendSteady")}{" "}
                        ({selectedStation.rate_of_rise_m_per_hr > 0 ? "+" : ""}
                        {selectedStation.rate_of_rise_m_per_hr.toFixed(3)} m/hr)
                      </span>
                    </span>
                  )}
                </div>

                {pointsLoading ? (
                  <div className="shimmer" style={{ height: 300 }} aria-busy="true" />
                ) : selectedStation ? (
                  <HydrographChart
                    stationId={selectedStation.station_id}
                    stationName={selectedStation.name}
                    alarmStageMeters={selectedStation.alarm_stage_m}
                    floodStageMeters={selectedStation.flood_stage_m}
                    observations={observations}
                    forecast={forecast}
                  />
                ) : (
                  <p className="empty-state body-small" data-empty="true" style={{ margin: 0 }}>
                    {t("Hydrograph.subEmpty")}
                  </p>
                )}
              </div>
            </>
          )}
        </section>

        <hr className="section-divider" />

        <section aria-label={t("Officials.sectionAria")}>
          <div className="section-header">
            <h2 className="headline-medium section-title">{t("Officials.title")}</h2>
          </div>
          <div className="disclosures-stack">
            <HarvestTriageCard onSelectCommune={setSelectedCommuneCode} />
            <AlertLog refreshTick={refreshTick} />
            <StatusSummary riskRows={riskRows} stations={stations} lastSync={lastSync} />
          </div>
        </section>

        <footer className="site-footer body-small">
          <span>{t("Footer.data")}</span>
          <Link href="/assistant" className="label-small">
            {t("Header.assistant")}
          </Link>
        </footer>
      </main>

      <BottomNav communeCode={selectedCommuneCode} />

      <AssessmentDialog
        communeCode={selectedCommuneCode}
        onClose={() => setSelectedCommuneCode(null)}
      />
    </div>
  );
}
