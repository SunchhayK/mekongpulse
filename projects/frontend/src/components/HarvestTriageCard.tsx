"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { RiskBadge } from "@/components/RiskBadge";
import { api, type HarvestTriageItem } from "@/lib/api";

const DISPLAY_LIMIT = 10;

export interface HarvestTriageCardProps {
  /** Scenario triage; when omitted the card fetches the live ranking. */
  items?: HarvestTriageItem[] | null;
  onSelectCommune: (communeCode: string) => void;
  /** Which dashboard mode supplied `items`; drives the subtitle. */
  mode?: "live" | "replay" | "scenario";
  /** Localized replay date shown in the replay subtitle. */
  replayDateLabel?: string;
}

export function HarvestTriageCard({
  items,
  onSelectCommune,
  mode = "live",
  replayDateLabel,
}: HarvestTriageCardProps) {
  const t = useTranslations("Harvest");
  const locale = useLocale();
  const scenario = items != null;
  const [liveItems, setLiveItems] = useState<HarvestTriageItem[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (scenario) return;
    let cancelled = false;
    api
      .harvestTriage()
      .then((payload) => {
        if (!cancelled) {
          setLiveItems(payload.items);
          setFailed(false);
        }
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [scenario]);

  const rows = (scenario ? items : liveItems) ?? [];
  const loading = !scenario && liveItems === null && !failed;

  return (
    <section className="surface surface--padded harvest-card" aria-label={t("title")}>
      <div className="harvest-head">
        <div>
          <h3 className="title-medium" style={{ margin: 0 }}>
            {t("title")}
          </h3>
          <p className="body-small muted" style={{ margin: "2px 0 0" }}>
            {!scenario
              ? t("subLive")
              : mode === "replay"
                ? t("subReplay", { date: replayDateLabel ?? "" })
                : t("subScenario")}
          </p>
        </div>
        <a
          className="btn btn--outline btn--compact label-small"
          href={api.harvestTriageCsvUrl()}
          download
        >
          {scenario ? t("csvLive") : t("csv")}
        </a>
      </div>

      {loading ? (
        <div className="shimmer" style={{ height: 96 }} aria-busy="true" />
      ) : failed ? (
        <p className="body-small muted" role="status">
          {t("loadFailed")}
        </p>
      ) : rows.length === 0 ? (
        <p className="body-small muted">
          {mode === "replay" && scenario ? t("emptyReplay") : t("empty")}
        </p>
      ) : (
        <ol className="harvest-list">
          {rows.slice(0, DISPLAY_LIMIT).map((item) => {
            const name =
              locale === "km"
                ? item.commune_name_kh || item.commune_name_en
                : item.commune_name_en || item.commune_name_kh;
            return (
              <li key={item.commune_code} className="harvest-row">
                <span className="harvest-rank mono" aria-label={t("rankAria", { rank: item.rank })}>
                  {item.rank}
                </span>
                <div className="harvest-main">
                  <div className="harvest-line">
                    <button
                      type="button"
                      className="harvest-name"
                      onClick={() => onSelectCommune(item.commune_code)}
                    >
                      {name}
                    </button>
                    <RiskBadge tier={item.tier} />
                    {item.lead_time_hours != null && (
                      <span className="harvest-lead label-small mono">
                        {t("lead", { hours: item.lead_time_hours })}
                      </span>
                    )}
                  </div>
                  <p className="harvest-action body-small" lang={locale === "km" ? "km" : "en"}>
                    {locale === "km" ? item.action_title_kh : item.action_title_en}
                    {item.province ? <span className="muted"> · {item.province}</span> : null}
                  </p>
                  {item.provenance.length > 0 && (
                    <div className="provenance-chips">
                      {item.provenance.map((tag) => (
                        <span key={tag} className="provenance-chip label-small mono">
                          {tag}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
