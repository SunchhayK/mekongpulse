"use client";

import { useTranslations } from "next-intl";
import type { Directive } from "@/lib/api";
import { pictogramFor, urgencyLevel, type PictogramKind } from "@/lib/pictogram";

const stroke = {
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 3,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
};

/** High-contrast 64×64 pictograms; navy strokes with a sky accent. */
function Pictogram({ kind }: { kind: PictogramKind }) {
  return (
    <svg className="pictogram-svg" viewBox="0 0 64 64" width="64" height="64" aria-hidden="true">
      {kind === "harvest" && (
        <>
          {/* rice sheaf */}
          <path {...stroke} d="M22 56V28M22 28c-6-4-8-10-8-16M22 28c6-4 8-10 8-16M22 36c-5-3-9-6-11-11M22 36c5-3 9-6 11-11" />
          <path {...stroke} stroke="var(--sky)" d="M16 46h12" />
          {/* sickle */}
          <path {...stroke} d="M38 18c10-4 20 4 18 14-1 5-5 8-9 9" />
          <path {...stroke} d="M47 41l-9 15" />
        </>
      )}
      {kind === "hold" && (
        <>
          {/* fertilizer bag */}
          <path {...stroke} d="M18 18h28l4 38H14z" />
          <path {...stroke} d="M18 18l4-6h20l4 6" />
          <path {...stroke} stroke="var(--sky)" d="M26 32h12M26 40h12" />
          {/* cross */}
          <circle cx="47" cy="47" r="12" fill="var(--paper)" stroke="var(--tier-danger)" strokeWidth="3" />
          <path {...stroke} stroke="var(--tier-danger)" d="M42 42l10 10M52 42L42 52" />
        </>
      )}
      {kind === "drain" && (
        <>
          {/* sluice gate */}
          <path {...stroke} d="M14 10v34M50 10v34M14 12h36" />
          <path {...stroke} d="M20 18h24v12H20z" />
          <path {...stroke} d="M32 18v-6" />
          {/* flowing water */}
          <path {...stroke} stroke="var(--sky)" d="M6 46c4 0 4-3 8-3s4 3 8 3 4-3 8-3 4 3 8 3 4-3 8-3 4 3 8 3 4-3 8-3" />
          <path {...stroke} stroke="var(--sky)" d="M6 55c4 0 4-3 8-3s4 3 8 3 4-3 8-3 4 3 8 3 4-3 8-3 4 3 8 3 4-3 8-3" />
          <path {...stroke} d="M40 36l8 0-3-3M48 36l-3 3" />
        </>
      )}
      {kind === "elevate" && (
        <>
          {/* high ground */}
          <path {...stroke} d="M4 48l18-22 10 10 10-16 18 28z" />
          {/* up arrow */}
          <path {...stroke} stroke="var(--sky)" d="M42 30V8M35 15l7-7 7 7" />
          {/* rising water */}
          <path {...stroke} stroke="var(--sky)" d="M4 57c4 0 4-3 8-3s4 3 8 3 4-3 8-3 4 3 8 3 4-3 8-3 4 3 8 3 4-3 8-3" />
        </>
      )}
      {kind === "watch" && (
        <>
          {/* river gauge staff */}
          <path {...stroke} d="M24 6v48" />
          <path {...stroke} d="M24 12h10M24 20h6M24 28h10M24 36h6M24 44h10" />
          {/* eye */}
          <path {...stroke} d="M38 24c4-6 16-6 20 0-4 6-16 6-20 0z" />
          <circle cx="48" cy="24" r="3" fill="currentColor" />
          {/* water */}
          <path {...stroke} stroke="var(--sky)" d="M4 50c4 0 4-3 8-3s4 3 8 3 4-3 8-3 4 3 8 3 4-3 8-3 4 3 8 3 4-3 8-3" />
        </>
      )}
    </svg>
  );
}

export interface ActionPictogramGridProps {
  directives: Directive[];
  locale: string;
}

export function ActionPictogramGrid({ directives, locale }: ActionPictogramGridProps) {
  const t = useTranslations("Pictogram");
  if (directives.length === 0) return null;
  const sorted = [...directives].sort((a, b) => a.priority - b.priority);
  const khmerFirst = locale === "km";
  return (
    <section className="pictogram-section" aria-label={t("aria")}>
      <h2 className="title-medium pictogram-heading">{t("title")}</h2>
      <ul className="pictogram-grid">
        {sorted.map((directive) => {
          const kind = pictogramFor(directive);
          return (
            <li
              key={directive.action_code}
              className="pictogram-card"
              data-kind={kind}
              data-urgency={urgencyLevel(directive.urgency)}
            >
              <span className="pictogram-icon" role="img" aria-label={t(`kind.${kind}`)}>
                <Pictogram kind={kind} />
              </span>
              <div className="pictogram-copy">
                <p className="pictogram-title" lang={khmerFirst ? "km" : "en"}>
                  {khmerFirst ? directive.title_kh : directive.title_en}
                </p>
                <p className="pictogram-instruction body-small" lang={khmerFirst ? "km" : "en"}>
                  {khmerFirst ? directive.instruction_kh : directive.instruction_en}
                </p>
                <p className="pictogram-alt body-small muted" lang={khmerFirst ? "en" : "km"}>
                  {khmerFirst ? directive.title_en : directive.title_kh}
                </p>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
