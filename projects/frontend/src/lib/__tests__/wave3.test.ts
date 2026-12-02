import { afterEach, describe, expect, it } from "bun:test";
import { api, API_BASE, harvestTriageQuery } from "../api";
import { pictogramFor, urgencyLevel } from "../pictogram";
import {
  buildScenarioRequest,
  presetRequest,
  SCENARIO_PRESETS,
  tierDeltas,
} from "../scenario-utils";
import en from "../../messages/en.json";
import km from "../../messages/km.json";

function flatten(node: unknown, prefix = ""): string[] {
  if (typeof node !== "object" || node === null) return [prefix];
  return Object.entries(node as Record<string, unknown>)
    .flatMap(([key, value]) => flatten(value, prefix ? `${prefix}.${key}` : key))
    .sort();
}

describe("i18n parity for wave 3 namespaces", () => {
  it("en and km share every key", () => {
    expect(flatten(en)).toEqual(flatten(km));
  });

  it("new namespaces exist in both locales with non-empty Khmer", () => {
    const kmFlat = km as unknown as Record<string, Record<string, unknown>>;
    for (const ns of ["Scenario", "Harvest", "Pictogram"]) {
      expect(kmFlat[ns]).toBeDefined();
    }
    for (const key of ["qrButton", "qrInstruction", "auditValid", "capValid", "capDownload"]) {
      const value = kmFlat.Watch[key];
      expect(typeof value).toBe("string");
      expect((value as string).length).toBeGreaterThan(0);
    }
    expect(kmFlat.Map.modeScenario).toBeDefined();
    expect(kmFlat.Commune.listenAria).toBeDefined();
  });
});

describe("ActionPictogramGrid mapping", () => {
  const cases: [string, string, string][] = [
    ["EMERGENCY_HARVEST_ACCELERATION", "HARVEST", "harvest"],
    ["ADVISORY_PREPARE_HARVEST", "MONITOR", "harvest"],
    ["VEGETABLE_EARLY_HARVEST", "HARVEST", "harvest"],
    ["HOLD_CHEMICAL_FERTILIZER", "FERTILIZER_HOLD", "hold"],
    ["FLOWERING_ADVISORY_INPUT_HOLD", "FERTILIZER_HOLD", "hold"],
    ["SLUICE_OPEN", "SLUICE_OPEN", "drain"],
    ["VEGETABLE_RAISED_BED_DRAINAGE", "SLUICE_OPEN", "drain"],
    ["LIVESTOCK_EVACUATE_HIGH_GROUND", "MONITOR", "elevate"],
    ["PROTECT_ASSETS_HIGH_GROUND", "MONITOR", "elevate"],
    ["MONITOR_NORMAL_OPERATIONS", "MONITOR", "watch"],
    ["LIVESTOCK_ADVISORY_WATCH", "MONITOR", "watch"],
    ["SOMETHING_NEW", "HARVEST", "harvest"],
    ["", "", "watch"],
  ];
  for (const [code, family, expected] of cases) {
    it(`${code || "(empty)"} / ${family || "(empty)"} -> ${expected}`, () => {
      expect(pictogramFor({ action_code: code, family })).toBe(expected);
    });
  }

  it("normalizes urgency", () => {
    expect(urgencyLevel("HIGH")).toBe("high");
    expect(urgencyLevel("medium")).toBe("medium");
    expect(urgencyLevel("LOW")).toBe("low");
    expect(urgencyLevel("INFO")).toBe("info");
    expect(urgencyLevel(undefined)).toBe("info");
  });
});

describe("scenario request builders", () => {
  it("encodes the two demo presets exactly", () => {
    expect(presetRequest(SCENARIO_PRESETS[0])).toEqual({
      station_deltas_m: { "014501": 1.2 },
      province_rain_deltas_mm: { Kandal: 90 },
    });
    expect(presetRequest(SCENARIO_PRESETS[1])).toEqual({
      station_deltas_m: { "014901": 2.5 },
      province_rain_deltas_mm: { "Prey Veng": 80 },
    });
  });

  it("clamps out-of-range values and drops zero deltas", () => {
    expect(
      buildScenarioRequest({ stationId: "014501", stationDeltaM: 9, province: "Takeo", rainDeltaMm: 0 }),
    ).toEqual({ station_deltas_m: { "014501": 6 }, province_rain_deltas_mm: {} });
    expect(
      buildScenarioRequest({ stationId: "014501", stationDeltaM: Number.NaN, province: "Takeo", rainDeltaMm: 999 }),
    ).toEqual({ station_deltas_m: {}, province_rain_deltas_mm: { Takeo: 250 } });
  });

  it("orders tier deltas from most to least severe", () => {
    const rows = tierDeltas({ baseline_counts: { NORMAL: 5 }, scenario_counts: { DANGER: 2, NORMAL: 3 } });
    expect(rows.map((row) => row.tier)).toEqual(["DANGER", "WARNING", "ADVISORY", "NORMAL"]);
    expect(rows[0]).toEqual({ tier: "DANGER", baseline: 0, scenario: 2 });
  });
});

describe("api wave 3 URL builders", () => {
  const originalFetch = globalThis.fetch;
  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it("builds harvest triage query with defaults", () => {
    expect(harvestTriageQuery()).toBe("crop_stage=RIPENING&min_tier=ADVISORY&limit=50");
    expect(harvestTriageQuery({ cropStage: "FLOWERING", minTier: "WARNING", limit: 5 })).toBe(
      "crop_stage=FLOWERING&min_tier=WARNING&limit=5",
    );
  });

  it("builds the CSV download URL against API_BASE", () => {
    expect(api.harvestTriageCsvUrl()).toBe(
      `${API_BASE}/api/v1/triage/harvest.csv?crop_stage=RIPENING&min_tier=ADVISORY&limit=50`,
    );
  });

  it("calls the scenario, triage, audit, and channel endpoints", async () => {
    const calls: { url: string; init?: RequestInit }[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      return new Response("{}", { status: 200, headers: { "content-type": "application/json" } });
    }) as typeof fetch;

    await api.simulateScenario({ station_deltas_m: { "014501": 1.2 }, province_rain_deltas_mm: {} });
    await api.harvestTriage();
    await api.watchAuditChain("tok");
    await api.watchChannelInfo();

    expect(calls.map((call) => call.url)).toEqual([
      `${API_BASE}/api/v1/scenarios/simulate`,
      `${API_BASE}/api/v1/triage/harvest?crop_stage=RIPENING&min_tier=ADVISORY&limit=50`,
      `${API_BASE}/api/v1/watch/audit-chain`,
      `${API_BASE}/api/v1/watch/channel-info`,
    ]);
    expect(calls[0].init?.method).toBe("POST");
    expect(new Headers(calls[2].init?.headers).get("authorization")).toBe("Bearer tok");
  });

  it("reads CAP XML as text with the validity header", async () => {
    let seenUrl = "";
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      seenUrl = String(input);
      return new Response("<alert/>", {
        status: 200,
        headers: { "content-type": "application/xml", "X-CAP-Valid": "true" },
      });
    }) as typeof fetch;

    const result = await api.watchCapXml("tok", "run 1");
    expect(seenUrl).toBe(`${API_BASE}/api/v1/watch/runs/run%201/cap.xml`);
    expect(result).toEqual({ xml: "<alert/>", valid: true });
  });
});
