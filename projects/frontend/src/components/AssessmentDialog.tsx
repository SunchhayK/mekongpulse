"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { EvidencePanel } from "@/components/EvidencePanel";
import { FieldReportsList } from "@/components/FieldReportsList";
import { Link } from "@/i18n/navigation";
import { api, ApiError, type Assessment, type EvidencePayload } from "@/lib/api";
import { formatDateTime } from "@/lib/design";
import { showForecastBadge } from "@/lib/risk-list-utils";
import {
  buildSyntheticCommuneDialog,
  type AssessmentDialogContext,
  type SyntheticCommuneDialog,
} from "@/lib/replay-utils";
import { CloseIcon, VolumeIcon } from "./icons";
import { RiskBadge } from "./RiskBadge";
import { VoicePlayer } from "./VoicePlayer";

export interface AssessmentDialogProps {
  /** Commune to assess; null closes the dialog */
  communeCode: string | null;
  /** Province of the selected commune, shown with the code to tell homonyms apart */
  province?: string | null;
  onClose: () => void;
  /** Notifies the page when a fresh assessment arrives */
  onAssessment?: (assessment: Assessment) => void;
  /**
   * Replay / What-if context. When set, the dialog renders a deterministic bulletin from
   * the replayed/simulated row and never calls the live assess/evidence APIs.
   */
  modeContext?: AssessmentDialogContext;
}

export type { AssessmentDialogContext };

/** "Name (080207) · Province": homonym communes stay distinguishable. */
function communeLabel(nameEn: string, code: string | null, province?: string | null): string {
  const withCode = code ? `${nameEn} (${code})` : nameEn;
  return province ? `${withCode} · ${province}` : withCode;
}

export function AssessmentDialog({
  communeCode,
  province,
  onClose,
  onAssessment,
  modeContext,
}: AssessmentDialogProps) {
  const t = useTranslations("Dialog");
  const evidenceT = useTranslations("Evidence");
  const reportsT = useTranslations("FieldReports");
  const communeT = useTranslations("Commune");
  const tierT = useTranslations("Tier");
  const locale = useLocale();
  const titleId = useId();
  const [assessment, setAssessment] = useState<Assessment | null>(null);
  const [loading, setLoading] = useState(false);
  const [generatingAudio, setGeneratingAudio] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<EvidencePayload | null>(null);
  const [evidenceLoading, setEvidenceLoading] = useState(false);
  const [evidenceError, setEvidenceError] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const requestId = useRef(0);
  const synthetic = useMemo(
    () => (modeContext ? buildSyntheticCommuneDialog(modeContext) : null),
    [modeContext],
  );
  const isSynthetic = synthetic !== null;

  // Open/close native <dialog> via showModal() so it lives in the browser top layer
  // above map overlays without manual z-index hacks, focus traps, or Esc handlers.
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (communeCode) {
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [communeCode]);

  // Light-dismiss fallback for browsers without <dialog closedby="any"> (e.g., Safari).
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || typeof HTMLDialogElement === "undefined") return;
    if ("closedBy" in HTMLDialogElement.prototype) return;

    const isOutside = (e: PointerEvent) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressedOutside = false;
    const onPointerDown = (e: PointerEvent) => {
      pressedOutside = isOutside(e);
    };
    const onPointerUp = (e: PointerEvent) => {
      if (pressedOutside && isOutside(e)) dialog.close();
    };
    dialog.addEventListener("pointerdown", onPointerDown);
    dialog.addEventListener("pointerup", onPointerUp);
    return () => {
      dialog.removeEventListener("pointerdown", onPointerDown);
      dialog.removeEventListener("pointerup", onPointerUp);
    };
  }, []);

  useEffect(() => {
    if (!communeCode || isSynthetic) {
      // Invalidate any in-flight live request so it cannot land in Replay/What-if.
      requestId.current += 1;
      setAssessment(null);
      setLoading(false);
      setGeneratingAudio(false);
      setError(null);
      return;
    }
    const id = ++requestId.current;
    setLoading(true);
    setGeneratingAudio(false);
    setError(null);
    api
      .assess(communeCode, undefined, { withAudio: false })
      .then((result) => {
        if (requestId.current !== id) return;
        setAssessment(result);
        onAssessment?.(result);
      })
      .catch((err) => {
        if (requestId.current !== id) return;
        setAssessment(null);
        setError(
          err instanceof ApiError && err.status === 409
            ? t("errorNoTelemetry", { code: communeCode })
            : err instanceof ApiError && err.status === 404
              ? t("errorNotFound", { code: communeCode })
              : t("errorUnavailable"),
        );
      })
      .finally(() => {
        if (requestId.current === id) setLoading(false);
      });
  }, [communeCode, isSynthetic, onAssessment, t]);

  async function generateVoice() {
    if (!communeCode || generatingAudio || isSynthetic) return;
    const id = requestId.current;
    setGeneratingAudio(true);
    try {
      const result = await api.assess(communeCode, undefined, { withAudio: true });
      if (requestId.current !== id) return;
      setAssessment(result);
      onAssessment?.(result);
    } catch {
      // keep existing text assessment visible
    } finally {
      if (requestId.current === id) setGeneratingAudio(false);
    }
  }

  useEffect(() => {
    if (!communeCode || isSynthetic) {
      setEvidence(null);
      setEvidenceError(null);
      setEvidenceLoading(false);
      return;
    }
    let cancelled = false;
    setEvidenceLoading(true);
    setEvidenceError(null);
    api
      .evidence(communeCode)
      .then((payload) => {
        if (!cancelled) setEvidence(payload);
      })
      .catch(() => {
        if (!cancelled) setEvidenceError(t("evidenceFailed"));
      })
      .finally(() => {
        if (!cancelled) setEvidenceLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- t is memoized per namespace
  }, [communeCode, isSynthetic]);

  const closedByProps = { closedby: "any" } as Record<string, string>;

  return (
    <dialog
      ref={dialogRef}
      className="assessment-dialog"
      aria-labelledby={titleId}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = "";
        onClose();
      }}
      {...closedByProps}
    >
      {communeCode && (
        <div className="dialog-inner">
          <div className="dialog-head">
            <div>
              {synthetic && modeContext ? (
                <>
                  <h1 id={titleId} className="dialog-title" lang="km">
                    {synthetic.communeNameKh}
                  </h1>
                  <p className="body-small muted" style={{ margin: "4px 0 0" }}>
                    {modeContext.mode === "replay"
                      ? t("replaySubtitle", {
                          name: communeLabel(
                            synthetic.communeNameEn,
                            communeCode,
                            synthetic.province,
                          ),
                          date: modeContext.dateLabel,
                        })
                      : t("scenarioSubtitle", {
                          name: communeLabel(synthetic.communeNameEn, communeCode, synthetic.province),
                        })}
                  </p>
                </>
              ) : assessment ? (
                <>
                  <h1 id={titleId} className="dialog-title" lang="km">
                    {assessment.commune_name_kh}
                  </h1>
                  <p className="body-small muted" style={{ margin: "4px 0 0" }}>
                    {t("updated", {
                      name: communeLabel(
                        assessment.commune_name_en,
                        assessment.commune_code,
                        province,
                      ),
                      time: formatDateTime(assessment.generated_at, locale),
                    })}
                  </p>
                </>
              ) : loading ? (
                <>
                  <h1 id={titleId} className="dialog-title">
                    {t("loadingTitle", { code: communeCode })}
                  </h1>
                  <p className="body-small muted" style={{ margin: "4px 0 0" }}>
                    {t("loadingBody")}
                  </p>
                </>
              ) : (
                <>
                  <h1 id={titleId} className="dialog-title" lang={evidence?.commune_name_kh ? "km" : undefined}>
                    {evidence?.commune_name_kh || t("fallbackTitle", { code: communeCode })}
                  </h1>
                  {evidence?.commune_name_en && (
                    <p className="body-small muted" style={{ margin: "4px 0 0" }}>
                      {communeLabel(evidence.commune_name_en, evidence.commune_code, province)}
                    </p>
                  )}
                </>
              )}
            </div>
            <button
              type="button"
              className="close-btn"
              onClick={() => dialogRef.current?.close()}
              aria-label={t("closeAria")}
              autoFocus
            >
              <CloseIcon />
            </button>
          </div>

          {synthetic && modeContext && (
            <SyntheticBody
              synthetic={synthetic}
              modeLabel={
                modeContext.mode === "replay"
                  ? t("replayPill", { date: modeContext.dateLabel })
                  : t("scenarioPill")
              }
            />
          )}

          {!isSynthetic && loading && (
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }} aria-busy="true">
              <div className="shimmer" style={{ height: 44 }} />
              <div className="shimmer" style={{ height: 96 }} />
              <div className="shimmer" style={{ height: 80 }} />
            </div>
          )}

          {!isSynthetic && !loading && error && (
            <p className="error-banner body-small" role="alert">
              {error}
            </p>
          )}

          {!isSynthetic && !loading && assessment && (
            <>
              <div className="commune-facts">
                <RiskBadge
                  tier={assessment.risk_tier}
                  leadTimeHours={assessment.lead_time_hours ?? undefined}
                  size="large"
                />
                {showForecastBadge(assessment.forecast_tier ?? evidence?.forecast_tier) && (
                  <span
                    className="forecast-badge label-small"
                    data-tier={assessment.forecast_tier ?? evidence?.forecast_tier ?? undefined}
                  >
                    {(assessment.forecast_lead_days ?? evidence?.forecast_lead_days) != null
                      ? tierT("forecastDays", {
                          days: (assessment.forecast_lead_days ?? evidence?.forecast_lead_days)!,
                          tier: tierT((assessment.forecast_tier ?? evidence?.forecast_tier)!),
                        })
                      : tierT("forecast", {
                          tier: tierT((assessment.forecast_tier ?? evidence?.forecast_tier)!),
                        })}
                  </span>
                )}
                {(assessment.confidence_score ??
                  evidence?.confidence_score ??
                  evidence?.confidence_breakdown?.score) != null && (
                  <span
                    className="confidence-pill label-small mono"
                    data-confidence={
                      assessment.confidence_level ?? evidence?.confidence ?? undefined
                    }
                  >
                    {tierT("confidencePct", {
                      pct: Math.round(
                        (assessment.confidence_score ??
                          evidence?.confidence_score ??
                          evidence?.confidence_breakdown?.score)!,
                      ),
                    })}
                  </span>
                )}
                {assessment.estimated && (
                  <span className="status-pill label-small">{t("estimated")}</span>
                )}
              </div>

              <div className="voice-card">
                {!assessment.audio && (
                  <div style={{ marginBottom: 10 }}>
                    <button
                      type="button"
                      className="btn btn--filled label-medium"
                      onClick={() => void generateVoice()}
                      disabled={generatingAudio}
                    >
                      <VolumeIcon />
                      <span>{generatingAudio ? communeT("listenLoading") : communeT("listen")}</span>
                    </button>
                  </div>
                )}
                <VoicePlayer
                  audioSrc={assessment.audio?.url}
                  durationSeconds={assessment.audio?.duration_seconds ?? undefined}
                  transcriptKhmer={assessment.khmer_bulletin}
                  transcriptEnglish={assessment.english_bulletin}
                />
              </div>

              {assessment.directives.length > 0 && (
                <div>
                  <h2 className="title-small" style={{ margin: "0 0 10px" }}>
                    {communeT("directivesTitle")}
                  </h2>
                  <ol className="directive-list">
                    {assessment.directives.map((directive) => (
                      <li key={directive.action_code}>
                        <div className="directive-content">
                          <div className="title-small" lang="km">
                            {directive.title_kh}
                          </div>
                          <div className="body-small" lang="km">
                            {directive.instruction_kh}
                          </div>
                          <div className="body-small muted" lang="en">
                            {directive.title_en}: {directive.instruction_en}
                          </div>
                        </div>
                      </li>
                    ))}
                  </ol>
                </div>
              )}
            </>
          )}

          {!isSynthetic && (
          <div className="disclosures-stack">
            <details className="disclosure">
              <summary className="label-medium">
                <span>{evidenceT("title")}</span>
                {evidence && (
                  <span className="disclosure-summary-meta label-small">
                    {evidenceT(`confidence.levels.${evidence.confidence}`)}
                    {(evidence.confidence_score ?? evidence.confidence_breakdown?.score) != null
                      ? ` · ${Math.round((evidence.confidence_score ?? evidence.confidence_breakdown?.score)!)}/100`
                      : ""}
                  </span>
                )}
              </summary>
              <div className="disclosure-body">
                {evidenceLoading ? (
                  <div className="shimmer" style={{ height: 120 }} aria-busy="true" />
                ) : evidence ? (
                  <EvidencePanel evidence={evidence} />
                ) : evidenceError ? (
                  <p className="body-small muted" style={{ margin: 0 }}>
                    {evidenceError}
                  </p>
                ) : null}
              </div>
            </details>

            <details className="disclosure">
              <summary className="label-medium">
                <span>{reportsT("title")}</span>
              </summary>
              <div className="disclosure-body">
                <FieldReportsList communeCode={communeCode} plain />
              </div>
            </details>
          </div>
          )}

          <div className="dialog-actions">
            <Link
              className="btn btn--filled label-medium"
              href={{ pathname: "/commune", query: { code: communeCode } }}
              onClick={() => dialogRef.current?.close()}
            >
              {isSynthetic ? t("openLivePage") : t("openFullPage")}
            </Link>
            <button
              type="button"
              className="btn btn--outline label-medium"
              onClick={() => dialogRef.current?.close()}
            >
              {t("close")}
            </button>
          </div>
        </div>
      )}
    </dialog>
  );
}

function formatSigned(value: number, digits: number): string {
  return `${value > 0 ? "+" : ""}${value.toFixed(digits)}`;
}

function SyntheticBody({
  synthetic,
  modeLabel,
}: {
  synthetic: SyntheticCommuneDialog;
  modeLabel: string;
}) {
  const t = useTranslations("Dialog");
  const communeT = useTranslations("Commune");
  const tierT = useTranslations("Tier");
  const st = synthetic.station;
  const rows: [string, string][] = [];
  if (st) {
    rows.push([t("gaugeLabel"), st.name]);
    rows.push([t("levelLabel"), t("meters", { value: st.levelM.toFixed(2) })]);
    rows.push([t("alarmLabel"), t("meters", { value: st.alarmM.toFixed(2) })]);
    rows.push([t("floodLabel"), t("meters", { value: st.floodM.toFixed(2) })]);
    rows.push([t("marginLabel"), t("meters", { value: formatSigned(-st.marginToAlarmM, 2) })]);
    if (synthetic.mode === "replay") {
      rows.push([t("change24hLabel"), t("meters", { value: formatSigned(st.delta24hM, 2) })]);
    }
    if (st.appliedDeltaM != null) {
      rows.push([t("appliedDeltaLabel"), t("meters", { value: formatSigned(st.appliedDeltaM, 2) })]);
    }
  }
  if (synthetic.mode === "scenario" && st?.appliedRainDeltaMm != null) {
    rows.push([
      t("appliedRainLabel"),
      t("millimeters", { value: formatSigned(st.appliedRainDeltaMm, 0) }),
    ]);
  }
  rows.push([t("scoreLabel"), t("scorePill", { score: synthetic.score })]);

  return (
    <>
      <div className="commune-facts">
        <RiskBadge
          tier={synthetic.tier}
          leadTimeHours={synthetic.leadTimeHours ?? undefined}
          size="large"
        />
        <span className="confidence-pill label-small mono">
          {t("scorePill", { score: synthetic.score })}
        </span>
        <span className="status-pill label-small">{modeLabel}</span>
        {synthetic.liveTier && synthetic.liveTier !== synthetic.tier && (
          <span className="forecast-badge label-small" data-tier={synthetic.tier}>
            {t("liveShift", { live: tierT(synthetic.liveTier), tier: tierT(synthetic.tier) })}
          </span>
        )}
      </div>

      <div className="voice-card">
        <p
          className="body-small"
          role="note"
          style={{ margin: "0 0 12px", color: "#b9c8e4", lineHeight: 1.6 }}
        >
          {synthetic.mode === "replay" ? t("replayNotice") : t("scenarioNotice")}
        </p>
        <div className="transcript-stack">
          <p
            className="body-medium"
            lang="km"
            style={{ margin: "0 0 10px", color: "#e8eefb", lineHeight: 1.85 }}
          >
            {synthetic.bulletinKh}
          </p>
          <p className="body-small" lang="en" style={{ margin: 0, color: "#c9d6ee", lineHeight: 1.6 }}>
            {synthetic.bulletinEn}
          </p>
        </div>
      </div>

      {synthetic.directives.length > 0 && (
        <div>
          <h2 className="title-small" style={{ margin: "0 0 10px" }}>
            {communeT("directivesTitle")}
          </h2>
          <ol className="directive-list">
            {synthetic.directives.map((directive) => (
              <li key={directive.action_code}>
                <div className="directive-content">
                  <div className="title-small" lang="km">
                    {directive.title_kh}
                  </div>
                  <div className="body-small" lang="km">
                    {directive.instruction_kh}
                  </div>
                  <div className="body-small muted" lang="en">
                    {directive.title_en}: {directive.instruction_en}
                  </div>
                </div>
              </li>
            ))}
          </ol>
        </div>
      )}

      <div className="disclosures-stack">
        <details className="disclosure" open>
          <summary className="label-medium">
            <span>{t("breakdownTitle")}</span>
          </summary>
          <div className="disclosure-body">
            {!st && (
              <p className="body-small muted" style={{ margin: "0 0 8px" }}>
                {t("noGauge")}
              </p>
            )}
            <dl style={{ margin: 0, display: "grid", gridTemplateColumns: "auto 1fr", gap: "6px 16px" }}>
              {rows.map(([label, value]) => (
                <div key={label} style={{ display: "contents" }}>
                  <dt className="body-small muted">{label}</dt>
                  <dd className="body-small mono" style={{ margin: 0 }}>
                    {value}
                  </dd>
                </div>
              ))}
            </dl>
            <h3 className="label-medium" style={{ margin: "12px 0 6px" }}>
              {t("driversLabel")}
            </h3>
            {synthetic.drivers.length > 0 ? (
              <ul className="body-small" style={{ margin: 0, paddingInlineStart: "1.2em", lineHeight: 1.6 }}>
                {synthetic.drivers.map((d) => (
                  <li key={d}>{d}</li>
                ))}
              </ul>
            ) : (
              <p className="body-small muted" style={{ margin: 0 }}>
                {t("noDrivers")}
              </p>
            )}
          </div>
        </details>
      </div>
    </>
  );
}
