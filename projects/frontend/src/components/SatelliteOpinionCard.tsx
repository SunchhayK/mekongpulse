"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { api, type SatelliteOpinion } from "@/lib/api";
import { agreementTone, localizedSummaries } from "@/lib/satellite-opinion";

export interface SatelliteOpinionCardProps {
  communeCode: string;
  sarSceneDate: string;
}

/** Gemini radar second opinion. Advisory only: never the official risk level. */
export function SatelliteOpinionCard({ communeCode, sarSceneDate }: SatelliteOpinionCardProps) {
  const t = useTranslations("Satellite.opinion");
  const locale = useLocale();
  const [opinion, setOpinion] = useState<SatelliteOpinion | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setOpinion(null);
    setFailed(false);
    api
      .satelliteOpinion(communeCode)
      .then((payload) => {
        if (!cancelled) setOpinion(payload);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [communeCode]);

  const tone = opinion ? agreementTone(opinion.agreement) : "muted";

  return (
    <div className="commune-sat-opinion" data-tone={tone} aria-live="polite">
      <div className="commune-sat-opinion-head">
        <div>
          <h3 className="title-small commune-sat-opinion-title">{t("title")}</h3>
          <p className="body-small muted" style={{ margin: "2px 0 0" }}>
            {t("subtitle", { date: opinion?.sar_scene_date ?? sarSceneDate })}
          </p>
        </div>
        {opinion && (
          <div className="commune-sat-opinion-badges">
            <span
              className="commune-sat-opinion-badge label-small"
              data-tone={tone}
              aria-label={t("agreementAria")}
            >
              {t(`agreement.${opinion.agreement}`)}
            </span>
            <span className="status-pill label-small">
              {t("confidence", { level: t(`confidenceLevels.${opinion.confidence}`) })}
            </span>
          </div>
        )}
      </div>

      {!opinion && !failed && (
        <p className="body-small muted" style={{ margin: 0 }} aria-busy="true">
          {t("loading")}
        </p>
      )}
      {failed && (
        <p className="body-small muted" style={{ margin: 0 }}>
          {t("unavailable")}
        </p>
      )}

      {opinion &&
        localizedSummaries(opinion, locale).map(({ lang, text }, index) => (
          <p
            key={lang}
            lang={lang}
            className={index === 0 ? "body-medium" : "body-small muted"}
            style={{ margin: 0 }}
          >
            {text}
          </p>
        ))}

      {opinion && opinion.caveats.length > 0 && (
        <div className="body-small muted">
          <span className="label-small">{t("caveatsTitle")}</span>
          <ul className="commune-sat-opinion-caveats" lang="en">
            {opinion.caveats.map((caveat) => (
              <li key={caveat}>{caveat}</li>
            ))}
          </ul>
        </div>
      )}

      {opinion?.agreement === "more_water_than_predicted" && (
        <p className="body-small" style={{ margin: 0 }}>
          {t("flaggedForReview")}
        </p>
      )}

      <p className="commune-sat-opinion-note body-small">{t("notOfficial")}</p>
    </div>
  );
}
