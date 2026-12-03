"use client";

import { useCallback, useEffect, useId, useMemo, useRef, useState, type CSSProperties } from "react";
import { useLocale, useTranslations } from "next-intl";
import { AlertLog } from "@/components/AlertLog";
import { AssessmentDialog, type AssessmentDialogContext } from "@/components/AssessmentDialog";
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
  type TelemetryCoverage,
} from "@/lib/api";
import { offlineGaugeSummary } from "@/lib/coverage-utils";
import {
  formatDateTime,
  formatNumber,
  TIER_META,
} from "@/lib/design";
import {
  applyScenarioStationDeltas,
  buildReplayCommuneRows,
  buildReplayHarvestTriage,
  buildReplayHydrograph,
  buildReplayStations,
  buildReplayStationTelemetry,
  defaultReplayDayIndex,
  formatReplayDate,
  formatReplayShortDate,
  REPLAY_QUICK_JUMPS,
  replayRecordedAt,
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
  const [coverage, setCoverage] = useState<TelemetryCoverage | null>(null);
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
        // Gauge coverage is informational: fetched beside the main load, never blocking it,
        // and a failure keeps the last known value.
        void api
          .telemetryCoverage()
          .then(setCoverage)
          .catch(() => undefined);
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
  const isReplay = mapMode === "replay" && replayFrame !== null && replayData !== null;
  const isScenario = mapMode === "scenario" && scenarioResult !== null;

  // Every data section on the page reads from these "active" values so Live, the
  // 2026 replay date and the what-if scenario stay in sync across map, list,
  // river levels, hydrograph, harvest triage and status summary.
  const activeRows: CommuneRiskRow[] =
    mapMode === "replay" && replayFrame
      ? replayFrame.rows
      : mapMode === "scenario" && scenarioRows
        ? scenarioRows
        : riskRows;

  const activeStations: StationTelemetry[] = useMemo(() => {
    if (mapMode === "replay" && replayFrame && replayData) {
      return buildReplayStationTelemetry(replayData, replayFrame.dayIdx, stations, locale);
    }
    if (mapMode === "scenario" && scenarioResult) {
      return applyScenarioStationDeltas(stations, scenarioResult.applied_station_deltas_m);
    }
    return stations;
  }, [mapMode, replayFrame, replayData, scenarioResult, stations, locale]);

  const selectedProvince = selectedCommuneCode
    ? (riskRows.find((r) => r.commune_code === selectedCommuneCode)?.province ?? null)
    : null;
  const offlineGauges = offlineGaugeSummary(coverage);

  // Replay / What-if commune dialog: render the replayed or simulated state instead of
  // the live assessment. Live mode passes undefined so the dialog is unchanged.
  const dialogModeContext = useMemo<AssessmentDialogContext | undefined>(() => {
    if (!selectedCommuneCode || mapMode === "live") return undefined;
    const row = activeRows.find((r) => r.commune_code === selectedCommuneCode);
    if (!row) return undefined;
    const liveRow = riskRows.find((r) => r.commune_code === selectedCommuneCode);
    const station = row.station_id
      ? activeStations.find((s) => s.station_id === row.station_id)
      : undefined;
    if (isReplay && replayFrame) {
      return {
        mode: "replay",
        dateIso: replayFrame.dateIso,
        dateLabel: replayFrame.dateLabel,
        row,
        station,
        liveRow,
      };
    }
    if (isScenario && scenarioResult) {
      return {
        mode: "scenario",
        row,
        liveRow,
        station,
        stationDeltaM: row.station_id
          ? scenarioResult.applied_station_deltas_m[row.station_id]
          : undefined,
        rainDeltaMm: row.province
          ? scenarioResult.applied_province_rain_deltas_mm[row.province]
          : undefined,
        cropStage: scenarioInitialRequest?.crop_stage,
      };
    }
    return undefined;
  }, [
    selectedCommuneCode,
    mapMode,
    activeRows,
    riskRows,
    activeStations,
    isReplay,
    replayFrame,
    isScenario,
    scenarioResult,
    scenarioInitialRequest,
  ]);

  const activeSelectedStation =
    activeStations.find((station) => station.station_id === selectedStationId) ??
    activeStations[0] ??
    null;

  const observations: HydroObservation[] = useMemo(
    () =>
      points.map((point) => ({
        timestamp: point.t,
        waterLevelMeters: point.level_m,
        rainfallMm: point.rain_mm ?? undefined,
      })),
    [points],
  );

  const replayStationId = isReplay ? (activeSelectedStation?.station_id ?? null) : null;
  const replayAlarmM = activeSelectedStation?.alarm_stage_m ?? 0;
  const replayObservations: HydroObservation[] | null = useMemo(() => {
    if (!replayFrame || !replayData || !replayStationId) return null;
    return buildReplayHydrograph(replayData, replayStationId, replayFrame.dayIdx, replayAlarmM);
  }, [replayFrame, replayData, replayStationId, replayAlarmM]);

  const activeObservations = replayObservations ?? observations;
  const activeForecast = replayObservations ? [] : forecast;
  const activePointsLoading = replayObservations ? false : pointsLoading;

  const replayTriage = useMemo(
    () => (replayFrame ? buildReplayHarvestTriage(replayFrame.rows, replayFrame.dateLabel) : null),
    [replayFrame],
  );

  const tierCounts = useMemo(() => {
    const counts: Record<FloodRiskTier, number> = {
      NORMAL: 0,
      ADVISORY: 0,
      WARNING: 0,
      DANGER: 0,
    };
    activeRows.forEach((row) => {
      counts[row.tier] = (counts[row.tier] ?? 0) + 1;
    });
    return counts;
  }, [activeRows]);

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

  const activeLastSync =
    isReplay && replayFrame ? replayRecordedAt(replayFrame.dateIso) : lastSync;

  const heroMetaText =
    isReplay && replayFrame
      ? t("Hero.replayMeta", { date: replayFrame.dateLabel, stations: activeStations.length })
      : isScenario && scenarioResult
        ? t("Hero.scenarioMeta", {
            communes: scenarioResult.communes_evaluated,
            escalated: formatNumber(scenarioResult.escalated_count, locale),
          })
        : lastSync
          ? t("Hero.updatedFrom", {
              time: formatDateTime(lastSync, locale),
              stations: stations.length,
            })
          : t("Hero.awaitingSync");

  const mapHint =
    mapMode === "replay" && replayFrame
      ? t("Map.replayHint", { count: replayFrame.rows.length, date: replayFrame.dateLabel })
      : scenarioRows
        ? t("Map.scenarioHint", { count: scenarioRows.length })
        : t("Map.hint", { count: riskRows.length });

  const goLive = useCallback(() => {
    setReplayPlaying(false);
    setMapMode("live");
  }, []);

  const headline = useMemo(() => {
    if (booting) return t("Hero.reading");
    if (tierCounts.DANGER > 0) return t("Hero.danger", { count: tierCounts.DANGER });
    if (tierCounts.WARNING > 0) return t("Hero.warning", { count: tierCounts.WARNING });
    if (tierCounts.ADVISORY > 0) return t("Hero.advisory", { count: tierCounts.ADVISORY });
    return t("Hero.allClear");
  }, [booting, tierCounts, t]);

  const stationMarginNote = useMemo(() => {
    if (!activeSelectedStation) return null;
    const diff = activeSelectedStation.alarm_stage_m - activeSelectedStation.level_m;
    if (diff < 0) {
      return t("Hydrograph.aboveAlarm", { meters: Math.abs(diff).toFixed(2) });
    }
    return t("Hydrograph.belowAlarm", { meters: diff.toFixed(2) });
  }, [activeSelectedStation, t]);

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
              <p className="hero-meta-text" title={heroMetaText}>
                {heroMetaText}
              </p>
              {mapMode === "live" ? (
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
              ) : (
                <button
                  type="button"
                  className="btn-link-quiet"
                  onClick={goLive}
                  aria-label={t("Hero.backToLiveAria")}
                >
                  <svg
                    width="16"
                    height="16"
                    viewBox="0 0 16 16"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.6"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M10 3.5L5.5 8L10 12.5" />
                  </svg>
                  <span>{t("Hero.backToLive")}</span>
                </button>
              )}
              {mapMode === "live" && offlineGauges && (
                <span
                  className="status-pill status-pill--muted offline-gauge-pill label-small"
                  title={t("Hero.offlineGaugesTitle")}
                >
                  {t("Hero.offlineGauges", {
                    stations: offlineGauges.stationNames,
                    withheld: offlineGauges.withheldCommunes,
                  })}
                </span>
              )}
              <span className="sr-only" role="status" aria-live="polite">
                {refreshStatus === "refreshing" || refreshStatus === "done"
                  ? refreshLabel
                  : refreshStatus === "error"
                    ? error ?? ""
                    : ""}
              </span>
            </div>
          </div>

          <CommuneSearch onPick={setSelectedCommuneCode} fallbackRows={activeRows} />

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
                <span className="body-small muted map-panel-hint" title={mapHint}>
                  {mapHint}
                </span>
              </div>
              <div className="map-mode-switch" role="group" aria-label={t("Map.modeAria")}>
                <button
                  type="button"
                  className="map-mode-btn label-small"
                  aria-pressed={mapMode === "live"}
                  onClick={goLive}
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

            <BasinMap
              communes={activeRows}
              stations={activeStations}
              tierFilter={tierFilter}
              selectedStationId={activeSelectedStation?.station_id}
              onSelectCommune={setSelectedCommuneCode}
              onSelectStation={setSelectedStationId}
              replay={mapMode === "replay" && replayFrame ? replayFrame.overlay : null}
            />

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
          </div>

          <RiskList
            rows={activeRows}
            tierFilter={tierFilter}
            onClearTierFilter={() => setTierFilter(null)}
            onSelect={setSelectedCommuneCode}
          />
        </section>

        <hr className="section-divider" />

        <section className="river-section" id="stations" aria-label={t("Stations.title")}>
          <div className="section-header" style={{ marginBottom: 0 }}>
            <h2 className="headline-medium section-title">{t("Stations.title")}</h2>
            <span className="body-small muted">
              {isReplay && replayFrame
                ? t("Stations.replayHint", { date: replayFrame.dateLabel })
                : isScenario
                  ? t("Stations.scenarioHint")
                  : t("Stations.hint")}
            </span>
          </div>

          {booting && activeStations.length === 0 ? (
            <div className="station-strip">
              <div className="shimmer" style={{ width: 140, height: 44 }} />
              <div className="shimmer" style={{ width: 140, height: 44 }} />
              <div className="shimmer" style={{ width: 140, height: 44 }} />
            </div>
          ) : activeStations.length === 0 ? (
            <p className="empty-state body-small" data-empty="true" style={{ margin: 0 }}>
              {t("Stations.empty")}
            </p>
          ) : (
            <>
              <div className="station-strip" role="group" aria-label={t("Stations.selectorAria")}>
                {activeStations.map((station) => {
                  const sTier = stationTier(station);
                  return (
                    <button
                      key={station.station_id}
                      type="button"
                      className="station-chip label-medium"
                      aria-pressed={station.station_id === activeSelectedStation?.station_id}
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
                      {activeSelectedStation
                        ? `${activeSelectedStation.name} (${activeSelectedStation.river})`
                        : t("Hydrograph.titleFallback")}
                    </h3>
                    {activeSelectedStation && (
                      <p className="body-small muted" style={{ margin: "4px 0 0" }}>
                        {t("Hydrograph.subActive", {
                          alarm: activeSelectedStation.alarm_stage_m.toFixed(2),
                          flood: activeSelectedStation.flood_stage_m.toFixed(2),
                        })}
                        {stationMarginNote ? `, ${stationMarginNote}` : ""}
                      </p>
                    )}
                  </div>
                  {activeSelectedStation && (
                    <span className="station-live">
                      <span className="value">{activeSelectedStation.level_m.toFixed(2)}</span>
                      <span className="muted body-medium">m</span>
                      <span
                        className="rate body-small"
                        data-direction={
                          activeSelectedStation.rate_of_rise_m_per_hr > 0.005
                            ? "rising"
                            : activeSelectedStation.rate_of_rise_m_per_hr < -0.005
                              ? "falling"
                              : "steady"
                        }
                      >
                        {activeSelectedStation.rate_of_rise_m_per_hr > 0.005
                          ? t("Hydrograph.trendRising")
                          : activeSelectedStation.rate_of_rise_m_per_hr < -0.005
                            ? t("Hydrograph.trendFalling")
                            : t("Hydrograph.trendSteady")}{" "}
                        ({activeSelectedStation.rate_of_rise_m_per_hr > 0 ? "+" : ""}
                        {activeSelectedStation.rate_of_rise_m_per_hr.toFixed(3)} m/hr)
                      </span>
                    </span>
                  )}
                </div>

                {activePointsLoading ? (
                  <div className="shimmer" style={{ height: 300 }} aria-busy="true" />
                ) : activeSelectedStation ? (
                  <HydrographChart
                    stationId={activeSelectedStation.station_id}
                    stationName={activeSelectedStation.name}
                    alarmStageMeters={activeSelectedStation.alarm_stage_m}
                    floodStageMeters={activeSelectedStation.flood_stage_m}
                    observations={activeObservations}
                    forecast={activeForecast}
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
            <HarvestTriageCard
              items={replayTriage ?? (isScenario ? scenarioResult.harvest_triage : undefined)}
              mode={replayTriage ? "replay" : isScenario ? "scenario" : "live"}
              replayDateLabel={replayFrame?.dateLabel}
              onSelectCommune={setSelectedCommuneCode}
            />
            {isReplay && (
              <p className="body-small muted replay-alert-note" role="note">
                {t("Officials.replayAlertNote")}
              </p>
            )}
            <AlertLog refreshTick={refreshTick} />
            <StatusSummary
              riskRows={activeRows}
              stations={activeStations}
              lastSync={activeLastSync}
              offlineGauges={mapMode === "live" ? offlineGauges : null}
            />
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
        province={selectedProvince}
        onClose={() => setSelectedCommuneCode(null)}
        modeContext={dialogModeContext}
      />
    </div>
  );
}
