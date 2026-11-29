// Client-side CSV export helpers (RFC 4180) for the officials' console.
// Pure string builders plus one DOM download shim; no server round-trip.

import type { CommuneRiskRow } from "./api";

const UTF8_BOM = "\ufeff";

/** Quote when a field holds a comma, a quote, a line break, or edge whitespace. */
const NEEDS_QUOTING = /[",\r\n]|^\s|\s$/;

/** OWASP CSV formula injection prefixes that spreadsheets interpret as formulas. */
const FORMULA_PREFIX = /^[=+\-@\t\r]/;

function csvField(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return "";
  let text = String(value);
  if (typeof value === "string" && FORMULA_PREFIX.test(text)) {
    text = `'${text}`;
  }
  if (!NEEDS_QUOTING.test(text)) return text;
  return `"${text.replace(/"/g, '""')}"`;
}

export function toCsv(rows: (string | number | null | undefined)[][]): string {
  // UTF-8 BOM: Excel otherwise mis-reads Khmer names as a legacy codepage.
  return UTF8_BOM + rows.map((row) => row.map(csvField).join(",")).join("\r\n");
}

export function downloadCsv(filename: string, csv: string): void {
  const content = csv.startsWith(UTF8_BOM) ? csv : `${UTF8_BOM}${csv}`;
  const blob = new Blob([content], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

const RISK_REGISTER_HEADER = [
  "commune_code",
  "commune_name_kh",
  "commune_name_en",
  "province",
  "tier",
  "score",
  "lead_time_hours",
  "forecast_tier",
  "forecast_lead_days",
  "confidence_score",
  "reason",
  "drivers",
  "station_id",
  "estimated",
  "lat",
  "lng",
  "updated_at",
];

export function riskRegisterCsv(rows: CommuneRiskRow[]): string {
  return toCsv([
    RISK_REGISTER_HEADER,
    ...rows.map((row) => [
      row.commune_code,
      row.commune_name_kh,
      row.commune_name_en,
      row.province,
      row.tier,
      row.score,
      row.lead_time_hours,
      row.forecast_tier ?? "",
      row.forecast_lead_days ?? "",
      row.confidence_score ?? "",
      row.reason ?? "",
      Array.isArray(row.drivers) ? row.drivers.join("; ") : "",
      row.station_id,
      row.estimated ? "true" : "false",
      row.lat,
      row.lng,
      row.updated_at,
    ]),
  ]);
}
