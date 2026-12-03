"use client";

import { useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import type { CommuneRiskRow, FloodRiskTier } from "@/lib/api";
import { downloadCsv, riskRegisterCsv } from "@/lib/csv";
import { formatNumber } from "@/lib/design";
import { computeRiskListView, showForecastBadge } from "@/lib/risk-list-utils";
import { RiskBadge } from "./RiskBadge";

export interface RiskListProps {
  rows: CommuneRiskRow[];
  tierFilter?: FloodRiskTier | null;
  onClearTierFilter?: () => void;
  onSelect: (communeCode: string) => void;
}

export function RiskList({
  rows,
  tierFilter = null,
  onClearTierFilter,
  onSelect,
}: RiskListProps) {
  const t = useTranslations("RiskList");
  const tierT = useTranslations("Tier");
  const locale = useLocale();
  const [province, setProvince] = useState("ALL");
  const [showAll, setShowAll] = useState(false);
  const [pageCount, setPageCount] = useState(1);

  useEffect(() => {
    setPageCount(1);
  }, [province, tierFilter, showAll]);

  const provinces = useMemo(() => {
    const set = new Set<string>();
    rows.forEach((row) => {
      if (row.province) set.add(row.province);
    });
    return [...set].sort();
  }, [rows]);

  const {
    provinceRows,
    filtered,
    visibleRows,
    exportRows,
    canToggleAll,
    hasMore,
    remainingCount,
  } = useMemo(
    () =>
      computeRiskListView({
        rows,
        province,
        tierFilter,
        showAll,
        pageCount,
      }),
    [rows, province, tierFilter, showAll, pageCount],
  );

  function exportCsv() {
    const now = new Date();
    const stamp = [
      now.getFullYear(),
      String(now.getMonth() + 1).padStart(2, "0"),
      String(now.getDate()).padStart(2, "0"),
    ].join("-");
    downloadCsv(`mekongpulse-risk-register-${stamp}.csv`, riskRegisterCsv(exportRows));
  }

  return (
    <section className="surface watch-panel" id="risk" aria-label={t("title")}>
      <div className="watch-panel-head">
        <div>
          <h2 className="title-medium" style={{ margin: 0 }}>
            {t("title")}
          </h2>
          {tierFilter && (
            <p className="body-small muted" style={{ margin: "2px 0 0" }}>
              {t("filteredBy", { tier: tierT(tierFilter) })}
            </p>
          )}
        </div>
        <div className="watch-panel-controls">
          {tierFilter && onClearTierFilter && (
            <button
              type="button"
              className="btn btn--outline btn--compact label-small"
              onClick={onClearTierFilter}
            >
              {t("clearFilter")}
            </button>
          )}
          <label>
            <span className="sr-only">{t("filterAria")}</span>
            <select
              className="province-select"
              id="province-filter"
              name="province"
              value={province}
              onChange={(event) => {
                setProvince(event.target.value);
                setShowAll(false);
              }}
            >
              <option value="ALL">
                {t("allProvinces", { count: formatNumber(rows.length, locale) })}
              </option>
              {provinces.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>

      {visibleRows.length === 0 ? (
        <div style={{ padding: 18 }}>
          <p className="empty-state body-small" data-empty="true" style={{ margin: 0 }}>
            {tierFilter ? t("emptyTier", { tier: tierT(tierFilter) }) : t("empty")}
          </p>
        </div>
      ) : (
        <ul className="commune-list">
          {visibleRows.map((row) => (
            <li key={row.commune_code}>
              <button
                type="button"
                className="commune-row-btn"
                onClick={() => onSelect(row.commune_code)}
                aria-label={t("rowAria", { name: row.commune_name_en, tier: tierT(row.tier) })}
              >
                <span className="commune-row-main">
                  <span className="title-small" lang="km">
                    {row.commune_name_kh}
                  </span>
                  <span className="body-small commune-row-sub">
                    {row.commune_name_en}
                    {row.province ? `, ${row.province}` : ""}
                  </span>
                </span>
                <span className="commune-row-badges">
                  <RiskBadge
                    tier={row.tier}
                    leadTimeHours={row.lead_time_hours ?? undefined}
                    size="small"
                  />
                  {showForecastBadge(row.forecast_tier) && (
                    <span className="forecast-badge label-small" data-tier={row.forecast_tier}>
                      {row.forecast_lead_days != null
                        ? tierT("forecastDays", {
                            days: row.forecast_lead_days,
                            tier: tierT(row.forecast_tier),
                          })
                        : tierT("forecast", { tier: tierT(row.forecast_tier) })}
                    </span>
                  )}
                  {row.confidence_score != null && (
                    <span
                      className="confidence-pill label-small mono"
                      data-confidence={row.confidence_level ?? undefined}
                    >
                      {Math.round(row.confidence_score)}%
                    </span>
                  )}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="watch-panel-foot">
        <div className="watch-panel-controls">
          {canToggleAll || (showAll && !tierFilter) ? (
            <button
              type="button"
              className="btn btn--outline btn--compact label-small"
              onClick={() => setShowAll((prev) => !prev)}
            >
              {showAll
                ? t("showElevated")
                : t("showAll", { count: formatNumber(provinceRows.length, locale) })}
            </button>
          ) : null}
          {hasMore && (
            <button
              type="button"
              className="btn btn--outline btn--compact label-small"
              onClick={() => setPageCount((prev) => prev + 1)}
            >
              {t("loadMore", { remaining: formatNumber(remainingCount, locale) })}
            </button>
          )}
          <span className="body-small muted">
            {visibleRows.length < filtered.length
              ? t("showingOf", {
                  shown: formatNumber(visibleRows.length, locale),
                  total: formatNumber(filtered.length, locale),
                })
              : t("countSummary", { count: formatNumber(filtered.length, locale) })}
          </span>
        </div>
        <button
          type="button"
          className="btn btn--outline btn--compact label-small no-print"
          onClick={exportCsv}
          disabled={exportRows.length === 0}
          aria-label={t("exportAria")}
        >
          {t("export")}
        </button>
      </div>
    </section>
  );
}
