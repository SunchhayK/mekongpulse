"use client";

import { useLocale, useTranslations } from "next-intl";
import type { EvidencePayload } from "@/lib/api";
import { formatDateTime, formatNumber, formatRate, intlLocale, TIER_META } from "@/lib/design";

export interface EvidencePanelProps {
  /** Deterministic provenance payload from GET /api/v1/communes/{code}/evidence */
  evidence: EvidencePayload;
}

const KNOWN_SOURCES = new Set(["live", "fallback", "cache"]);

function formatPercent(value: number): number {
  if (value > 0 && value <= 1) return Math.round(value * 100);
  return Math.max(0, Math.min(100, Math.round(value)));
}

function formatOutlookDate(isoDate: string, locale: string): string {
  const date = new Date(isoDate);
  if (Number.isNaN(date.getTime())) return isoDate;
  return new Intl.DateTimeFormat(intlLocale(locale), {
    timeZone: "Asia/Phnom_Penh",
    day: "2-digit",
    month: "short",
  }).format(date);
}

/**
 * Compact trust panel: why this risk tier is credible (confidence, QC,
 * cross-checks, the evidence chain) and what it cannot claim (limitations).
 * Payload detail strings are already localized server-side (detail_kh /
 * text_kh); the panel picks the one matching the UI locale instead of
 * re-translating them.
 */
export function EvidencePanel({ evidence }: EvidencePanelProps) {
  const t = useTranslations("Evidence");
  const tierT = useTranslations("Tier");
  const locale = useLocale();
  const payloadText = (en: string, kh: string) => (locale === "km" ? kh : en);
  const { station } = evidence;

  const sourceLabel = KNOWN_SOURCES.has(station.source)
    ? t(`station.sources.${station.source}`)
    : station.source;

  const reasonLabel = (id: string) =>
    t.has(`confidence.reasons.${id}`) ? t(`confidence.reasons.${id}`) : id.replace(/_/g, " ");

  const crossCheckLabel = (id: string) =>
    t.has(`crossChecks.${id}`) ? t(`crossChecks.${id}`) : id.replace(/_/g, " ");

  const qcCheckLabel = (id: string) =>
    t.has(`qc.checks.${id}`) ? t(`qc.checks.${id}`) : id.replace(/_/g, " ");

  const activeSourceLabel = (id: string) =>
    t.has(`sources.${id}`) ? t(`sources.${id}`) : id.replace(/_/g, " ");

  const numericConfidence =
    evidence.confidence_score ?? evidence.confidence_breakdown?.score ?? null;
  const breakdown = evidence.confidence_breakdown ?? null;
  const activeSources = breakdown?.sources_used ?? [];
  const factors = breakdown?.factors ?? [];
  const outlook = (evidence.daily_outlook ?? []).slice(0, 10);

  return (
    <div className="evidence-panel">
      <div className="evidence-head">
        <span className="confidence-chip label-medium" data-confidence={evidence.confidence}>
          <span className="dot" aria-hidden="true" />
          {t("confidenceLabel")} · {t(`confidence.levels.${evidence.confidence}`)}
          {numericConfidence != null ? ` · ${Math.round(numericConfidence)}/100` : ""}
        </span>
        <span className="body-small muted">
          {t("score", { score: formatNumber(evidence.score, locale) })} ·{" "}
          {t("generatedAt", { time: formatDateTime(evidence.generated_at, locale) })}
        </span>
      </div>

      {evidence.confidence_reasons.length > 0 && (
        <ul className="evidence-reasons" aria-label={t("reasonsAria")}>
          {evidence.confidence_reasons.map((id) => (
            <li key={id} className="evidence-reason label-small">
              {reasonLabel(id)}
            </li>
          ))}
        </ul>
      )}

      {activeSources.length > 0 && (
        <div className="evidence-sources-wrap">
          <span className="label-small muted">{t("sources.title")}</span>
          <ul className="evidence-sources">
            {activeSources.map((src) => (
              <li key={src} className="evidence-source-pill label-small">
                {activeSourceLabel(src)}
              </li>
            ))}
          </ul>
        </div>
      )}

      {factors.length > 0 && (
        <div className="evidence-block">
          <div className="evidence-block-head">
            <h3 className="evidence-block-title">{t("breakdown.title")}</h3>
            <div className="evidence-breakdown-meta">
              {breakdown?.calibrated && (
                <span className="evidence-source-pill label-small">{t("breakdown.calibrated")}</span>
              )}
              {(breakdown?.horizon_days ?? evidence.forecast_horizon_days) != null && (
                <span className="body-small muted">
                  {t("breakdown.horizon", {
                    days: breakdown?.horizon_days ?? evidence.forecast_horizon_days ?? 7,
                  })}
                </span>
              )}
            </div>
          </div>
          <ul className="confidence-factors">
            {factors.map((factor) => {
              const scorePct = formatPercent(factor.score);
              const weightPct = formatPercent(factor.weight);
              return (
                <li key={factor.id} className="confidence-factor" data-status={factor.status}>
                  <div className="confidence-factor-head">
                    <span className="label-medium">
                      {payloadText(factor.label_en, factor.label_kh)}
                    </span>
                    <span className="confidence-factor-nums label-small mono">
                      <span className="muted">{t("breakdown.weight", { pct: weightPct })}</span>
                      {" · "}
                      <span>{scorePct}%</span>
                    </span>
                  </div>
                  <div className="confidence-bar-track" aria-hidden="true">
                    <span
                      className="confidence-bar-fill"
                      data-status={factor.status}
                      style={{ width: `${scorePct}%` }}
                    />
                  </div>
                  <p className="body-small muted confidence-factor-detail">
                    {payloadText(factor.detail_en, factor.detail_kh)}
                  </p>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {outlook.length > 0 && (
        <div className="evidence-block">
          <h3 className="evidence-block-title">
            {t("outlook.title", { days: outlook.length })}
          </h3>
          <div className="outlook-strip" role="list">
            {outlook.map((day) => {
              const confPct = Math.round(day.confidence_score);
              const hasRain = day.rain_mm != null && day.rain_mm > 0;
              return (
                <div
                  key={`${day.forecast_date}-${day.lead_day}`}
                  className="outlook-day"
                  data-tier={day.tier}
                  role="listitem"
                >
                  <div className="outlook-day-head">
                    <span className="label-small">{formatOutlookDate(day.forecast_date, locale)}</span>
                    <span className="label-small mono muted">
                      {t("outlook.leadDay", { day: day.lead_day })}
                    </span>
                  </div>
                  <div className="outlook-day-tier label-small">
                    <span
                      className="tier-dot"
                      style={{ background: TIER_META[day.tier].color }}
                      aria-hidden="true"
                    />
                    <span>{tierT(day.tier)}</span>
                  </div>
                  <div className="outlook-day-metrics body-small mono muted">
                    {hasRain ? (
                      <>
                        <span>{t("outlook.rain", { mm: day.rain_mm!.toFixed(0) })}</span>
                        {day.rain_p90_mm != null && day.rain_p90_mm > 0 && (
                          <span>{t("outlook.rainP90", { mm: day.rain_p90_mm.toFixed(0) })}</span>
                        )}
                      </>
                    ) : day.discharge_median_m3s != null ? (
                      <span>
                        {t("outlook.discharge", {
                          value: formatNumber(Math.round(day.discharge_median_m3s), locale),
                        })}
                      </span>
                    ) : day.projected_level_m != null ? (
                      <span>{t("outlook.level", { value: day.projected_level_m.toFixed(2) })}</span>
                    ) : (
                      <span>—</span>
                    )}
                  </div>
                  <div className="outlook-day-conf label-small mono">
                    {t("outlook.confidence", { score: confPct })}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div className="evidence-block">
        <h3 className="evidence-block-title">{t("station.title")}</h3>
        <p className="body-medium" style={{ margin: "0 0 6px" }}>
          {station.name} <span className="mono body-small muted">{station.station_id}</span>
        </p>
        <dl className="evidence-facts">
          <div className="evidence-fact">
            <dt className="label-small">{t("station.source")}</dt>
            <dd className="body-small">{sourceLabel}</dd>
          </div>
          <div className="evidence-fact">
            <dt className="label-small">{t("station.recordedAt")}</dt>
            <dd className="body-small mono">{formatDateTime(station.recorded_at, locale)}</dd>
          </div>
          <div className="evidence-fact">
            <dt className="label-small">{t("station.freshness")}</dt>
            <dd className="body-small">
              {t(`station.freshnessLevels.${station.freshness}`)} ·{" "}
              {t("station.ageMinutes", { count: station.age_minutes })}
            </dd>
          </div>
          <div className="evidence-fact">
            <dt className="label-small">{t("station.distance")}</dt>
            <dd className="body-small">
              {station.distance_km == null
                ? t("station.distanceUnknown")
                : t("station.distanceKm", { km: station.distance_km.toFixed(1) })}
            </dd>
          </div>
          <div className="evidence-fact">
            <dt className="label-small">{t("station.level")}</dt>
            <dd className="body-small mono">
              {station.level_m.toFixed(2)} m · {formatRate(station.rate_of_rise_m_per_hr)}
            </dd>
          </div>
          <div className="evidence-fact">
            <dt className="label-small">{t("station.stages")}</dt>
            <dd className="body-small mono">
              {station.alarm_stage_m.toFixed(2)} m / {station.flood_stage_m.toFixed(2)} m
            </dd>
          </div>
        </dl>
      </div>

      <div className="evidence-block">
        <div className="evidence-block-head">
          <h3 className="evidence-block-title">{t("qc.title")}</h3>
          <span className="evidence-verdict label-small" data-status={evidence.qc.status}>
            {t(`qc.statuses.${evidence.qc.status}`)}
          </span>
        </div>
        <ul className="evidence-checks">
          {evidence.qc.checks.map((check) => (
            <li key={check.id} data-status={check.status}>
              <span className="status-dot" aria-hidden="true" />
              <span className="check-name label-medium">{qcCheckLabel(check.id)}</span>
              <span className="evidence-verdict label-small" data-status={check.status}>
                {t(`qc.statuses.${check.status}`)}
              </span>
              <p className="body-small muted check-detail">
                {payloadText(check.detail, check.detail_kh)}
              </p>
            </li>
          ))}
        </ul>
      </div>

      <div className="evidence-block">
        <h3 className="evidence-block-title">{t("crossChecks.title")}</h3>
        <ul className="evidence-checks">
          {evidence.cross_checks.map((check) => (
            <li key={check.id} data-status={check.status}>
              <span className="status-dot" aria-hidden="true" />
              <span className="check-name label-medium">{crossCheckLabel(check.id)}</span>
              <span className="evidence-verdict label-small" data-status={check.status}>
                {t(`crossChecks.statuses.${check.status}`)}
              </span>
              <p className="body-small muted check-detail">
                {payloadText(check.detail, check.detail_kh)}
              </p>
            </li>
          ))}
        </ul>
      </div>

      <div className="evidence-block">
        <h3 className="evidence-block-title">{t("chain.title")}</h3>
        <ol className="evidence-chain">
          {evidence.evidence_chain.map((step) => (
            <li key={step.id} className="body-small">
              {payloadText(step.text_en, step.text_kh)}
            </li>
          ))}
        </ol>
      </div>

      <p className="evidence-limitations body-small" role="note">
        <strong>{t("limitations.title")}</strong>{" "}
        {payloadText(evidence.limitations.text_en, evidence.limitations.text_kh)}
      </p>
    </div>
  );
}
