// Maps agronomic directives to zero-literacy pictograms.

import type { Directive } from "@/lib/api";

export type PictogramKind = "harvest" | "hold" | "drain" | "elevate" | "watch";
export type UrgencyLevel = "high" | "medium" | "low" | "info";

const ELEVATE_KEYWORDS = [
  "HIGH_GROUND",
  "EVACUATE",
  "RELOCATION",
  "SHELTER",
  "PROTECT_ASSETS",
  "SUBMERGENCE",
  "MULTIDAY",
];

/** Action code keywords win over the coarse family; unknown codes fall back to "watch". */
export function pictogramFor(directive: Pick<Directive, "action_code" | "family">): PictogramKind {
  const code = (directive.action_code || "").toUpperCase();
  const family = (directive.family || "").toUpperCase();
  if (code.includes("HARVEST")) return "harvest";
  if (code.includes("HOLD") || code.includes("FERTILIZER")) return "hold";
  if (code.includes("SLUICE") || code.includes("DRAIN")) return "drain";
  if (ELEVATE_KEYWORDS.some((keyword) => code.includes(keyword))) return "elevate";
  if (family === "HARVEST") return "harvest";
  if (family === "FERTILIZER_HOLD") return "hold";
  if (family === "SLUICE_OPEN") return "drain";
  return "watch";
}

export function urgencyLevel(urgency: string | null | undefined): UrgencyLevel {
  const value = (urgency || "").toUpperCase();
  if (value === "HIGH" || value === "CRITICAL") return "high";
  if (value === "MEDIUM") return "medium";
  if (value === "LOW") return "low";
  return "info";
}
