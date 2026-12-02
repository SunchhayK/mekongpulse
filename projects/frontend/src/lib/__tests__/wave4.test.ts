import { afterEach, describe, expect, it } from "bun:test";
import {
  api,
  API_BASE,
  type AdvisorScenarioPayload,
  type CommuneRiskRow,
  type ScenarioMapRow,
  type ScenarioResult,
} from "../api";
import {
  buildScenarioMapHref,
  buildScenarioRequest,
  consumePendingScenario,
  formatAudioDeliverySeconds,
  parseScenarioQuery,
  PENDING_SCENARIO_STORAGE_KEY,
  savePendingScenario,
  SCENARIO_PROVINCES,
  scenarioRowsToRiskRows,
} from "../scenario-utils";
import en from "../../messages/en.json";
import km from "../../messages/km.json";

function flatten(node: unknown, prefix = ""): string[] {
  if (typeof node !== "object" || node === null) return [prefix];
  return Object.entries(node as Record<string, unknown>)
    .flatMap(([key, value]) => flatten(value, prefix ? `${prefix}.${key}` : key))
    .sort();
}

describe("buildScenarioMapHref / parseScenarioQuery", () => {
  it("round-trips station, delta, province and rain", () => {
    const request = {
      station_deltas_m: { "014501": 1.2 },
      province_rain_deltas_mm: { "Prey Veng": 90 },
    };
    const href = buildScenarioMapHref(request);
    expect(href.startsWith("/?mode=scenario&")).toBe(true);
    const parsed = parseScenarioQuery(href.slice(1));
    expect(parsed.modeScenario).toBe(true);
    expect(parsed.request).toEqual(request);
  });

  it("encodes only the parts that are present", () => {
    const href = buildScenarioMapHref({ station_deltas_m: {}, province_rain_deltas_mm: { Kandal: 50 } });
    expect(href).toBe("/?mode=scenario&p=Kandal%3A50");
    expect(parseScenarioQuery(href.slice(1)).request).toEqual({
      station_deltas_m: {},
      province_rain_deltas_mm: { Kandal: 50 },
    });
  });

  it("round-trips every station and province override", () => {
    const request = {
      station_deltas_m: { "014501": 1.2, "014901": 2.5, "019806": -0.5 },
      province_rain_deltas_mm: { "Prey Veng": 90, Kandal: 120, "Kampong Cham": 40 },
    };
    const href = buildScenarioMapHref(request);
    const params = new URLSearchParams(href.slice(2));
    expect(params.getAll("s")).toHaveLength(3);
    expect(params.getAll("p")).toHaveLength(3);
    expect(parseScenarioQuery(href.slice(1))).toEqual({ modeScenario: true, request });
  });

  it("still parses legacy single-station links", () => {
    expect(parseScenarioQuery("?mode=scenario&station=014501&delta=1.5").request).toEqual({
      station_deltas_m: { "014501": 1.5 },
      province_rain_deltas_mm: {},
    });
    expect(
      parseScenarioQuery("?mode=scenario&station=014501&delta=1&province=Takeo&rain=60").request,
    ).toEqual({ station_deltas_m: { "014501": 1 }, province_rain_deltas_mm: { Takeo: 60 } });
  });

  it("merges new and legacy params, first value wins per key", () => {
    const parsed = parseScenarioQuery(
      "?mode=scenario&s=014501:2&s=014501:4&station=014901&delta=1&p=Kandal:30&province=Kandal&rain=99",
    );
    expect(parsed.request).toEqual({
      station_deltas_m: { "014501": 2, "014901": 1 },
      province_rain_deltas_mm: { Kandal: 30 },
    });
  });

  it("drops malformed repeated pairs and clamps each one", () => {
    const parsed = parseScenarioQuery(
      "?mode=scenario&s=014501:abc&s=:1&s=bad%20id:1&s=014901&s=019802:-9&s=019806:42&p=Atlantis:50&p=Takeo:900&p=Kandal:0",
    );
    expect(parsed.request).toEqual({
      station_deltas_m: { "019802": -5, "019806": 10 },
      province_rain_deltas_mm: { Takeo: 500 },
    });
  });

  it("ignores queries without mode=scenario", () => {
    expect(parseScenarioQuery("?station=014501&delta=1")).toEqual({ modeScenario: false, request: null });
    expect(parseScenarioQuery("")).toEqual({ modeScenario: false, request: null });
  });

  it("drops invalid params and clamps out-of-range values", () => {
    const junk = parseScenarioQuery(
      "?mode=scenario&station=%3Cscript%3E&delta=2&province=Atlantis&rain=abc",
    );
    expect(junk).toEqual({ modeScenario: true, request: null });

    const clamped = parseScenarioQuery("?mode=scenario&station=014901&delta=99&province=Takeo&rain=-5");
    expect(clamped.request).toEqual({
      station_deltas_m: { "014901": 10 },
      province_rain_deltas_mm: {},
    });
  });
});

describe("SCENARIO_PROVINCES (25-province allow-list)", () => {
  it("lists all 25 canonical provinces with the floodplain core first", () => {
    expect(SCENARIO_PROVINCES).toHaveLength(25);
    expect(new Set(SCENARIO_PROVINCES).size).toBe(25);
    expect(SCENARIO_PROVINCES[0]).toBe("Kandal");
    for (const name of ["Battambang", "Siemreap", "Pursat", "Kampong Thom", "Phnom Penh", "Kep", "Pailin"]) {
      expect(SCENARIO_PROVINCES).toContain(name);
    }
  });

  it("round-trips Tonle Sap and Phnom Penh provinces", () => {
    const request = {
      station_deltas_m: {},
      province_rain_deltas_mm: { Battambang: 60, Siemreap: 70, Pursat: 80, "Kampong Thom": 90, "Phnom Penh": 100 },
    };
    const href = buildScenarioMapHref(request);
    expect(parseScenarioQuery(href.slice(1))).toEqual({ modeScenario: true, request });
  });

  it("matches case-insensitively, normalizes Siem Reap, and rejects unknown names", () => {
    const parsed = parseScenarioQuery(
      "?mode=scenario&p=battambang:40&p=PHNOM%20PENH:50&p=Siem%20Reap:60&p=Atlantis:70&province=kampong%20thom&rain=30",
    );
    expect(parsed.request).toEqual({
      station_deltas_m: {},
      province_rain_deltas_mm: { Battambang: 40, "Phnom Penh": 50, Siemreap: 60, "Kampong Thom": 30 },
    });
    expect(parseScenarioQuery("?mode=scenario&p=Atlantis:50")).toEqual({ modeScenario: true, request: null });
  });

  it("keeps the first value when two spellings map to one province", () => {
    expect(parseScenarioQuery("?mode=scenario&p=Siemreap:20&p=siem%20reap:90").request).toEqual({
      station_deltas_m: {},
      province_rain_deltas_mm: { Siemreap: 20 },
    });
  });
});

describe("formatAudioDeliverySeconds", () => {
  const published = "2026-12-02T03:00:00.000Z";

  it("formats normal and sub-second deliveries", () => {
    expect(formatAudioDeliverySeconds(published, "2026-12-02T03:00:01.400Z")).toBe("1.4");
    expect(formatAudioDeliverySeconds(published, "2026-12-02T03:00:00.350Z")).toBe("0.35");
  });

  it("returns null for missing, negative, zero or stale timings", () => {
    expect(formatAudioDeliverySeconds(published, null)).toBeNull();
    expect(formatAudioDeliverySeconds(null, "2026-12-02T03:00:01.400Z")).toBeNull();
    expect(formatAudioDeliverySeconds(undefined, undefined)).toBeNull();
    expect(formatAudioDeliverySeconds(published, "2026-12-02T02:59:59.000Z")).toBeNull();
    expect(formatAudioDeliverySeconds(published, published)).toBeNull();
    expect(formatAudioDeliverySeconds(published, "2026-12-02T03:01:01.000Z")).toBeNull();
    expect(formatAudioDeliverySeconds("not-a-date", "2026-12-02T03:00:01.000Z")).toBeNull();
  });
});

describe("pending scenario handoff", () => {
  const store = new Map<string, string>();
  const fakeStorage = {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
  };
  const globalAny = globalThis as unknown as { window?: unknown };
  const originalWindow = globalAny.window;

  afterEach(() => {
    store.clear();
    globalAny.window = originalWindow;
  });

  const payload: AdvisorScenarioPayload = {
    request: { station_deltas_m: { "014501": 1 }, province_rain_deltas_mm: {} },
    result: { scenario_risks: [{ commune_code: "010101" }] } as unknown as ScenarioResult,
  };

  it("returns null without a window (SSR)", () => {
    globalAny.window = undefined;
    expect(consumePendingScenario()).toBeNull();
  });

  it("consumes a fresh payload once", () => {
    globalAny.window = { sessionStorage: fakeStorage };
    savePendingScenario(payload, 1_000);
    expect(store.has(PENDING_SCENARIO_STORAGE_KEY)).toBe(true);
    expect(consumePendingScenario(1_000 + 60_000)).toEqual(payload);
    expect(consumePendingScenario(1_000 + 60_000)).toBeNull();
  });

  const slimRow: ScenarioMapRow = {
    commune_code: "080101",
    commune_name_kh: "ឃុំ",
    commune_name_en: "Commune",
    province: "Kandal",
    lat: 11.5,
    lng: 104.9,
    tier: "WARNING",
    score: 0.71,
    lead_time_hours: 18,
    station_id: "033401",
    station_level_m: 9.4,
    estimated: false,
  };

  it("round-trips a slim ScenarioMapRow payload", () => {
    globalAny.window = { sessionStorage: fakeStorage };
    const slim: AdvisorScenarioPayload = {
      request: {
        station_deltas_m: { "014501": 1.2, "014901": 2 },
        province_rain_deltas_mm: { Kandal: 90 },
      },
      result: { scenario_risks: [slimRow, { ...slimRow, commune_code: "080102" }] } as unknown as ScenarioResult,
    };
    savePendingScenario(slim, 5_000);
    const restored = consumePendingScenario(5_000 + 1_000);
    expect(restored).toEqual(slim);
    expect("reason" in (restored?.result.scenario_risks[0] ?? {})).toBe(false);
  });

  it("discards stale or malformed payloads", () => {
    globalAny.window = { sessionStorage: fakeStorage };
    savePendingScenario(payload, 1_000);
    expect(consumePendingScenario(1_000 + 11 * 60_000)).toBeNull();
    expect(store.has(PENDING_SCENARIO_STORAGE_KEY)).toBe(false);
    store.set(PENDING_SCENARIO_STORAGE_KEY, "{not json");
    expect(consumePendingScenario()).toBeNull();
  });
});

describe("CAP feed URL", () => {
  it("points at the public Atom feed", () => {
    expect(api.capFeedUrl()).toBe(`${API_BASE}/api/v1/cap/feed.xml`);
  });
});

describe("i18n parity (wave 4)", () => {
  it("en and km share every key", () => {
    expect(flatten(en)).toEqual(flatten(km));
  });

  it("new keys exist with non-empty Khmer", () => {
    const kmFlat = km as unknown as Record<string, Record<string, Record<string, string>>>;
    expect(kmFlat.Officer.tools.simulate_basin_scenario.length).toBeGreaterThan(0);
    expect(kmFlat.Officer.tools.get_harvest_triage.length).toBeGreaterThan(0);
    expect(kmFlat.Officer.scenarioCard.viewOnMap.length).toBeGreaterThan(0);
    const watch = kmFlat.Watch as unknown as Record<string, string>;
    for (const key of ["voiceDelivered", "voiceDeliveredIn", "capFeed"]) {
      expect(watch[key].length).toBeGreaterThan(0);
    }
  });
});

describe("scenarioRowsToRiskRows", () => {
  const slim: ScenarioMapRow = {
    commune_code: "080101",
    commune_name_kh: "ឃុំ",
    commune_name_en: "Commune",
    province: "Kandal",
    lat: 11.5,
    lng: 104.9,
    tier: "DANGER",
    score: 0.9,
    lead_time_hours: 6,
    station_id: "033401",
    station_level_m: 10.1,
    estimated: true,
  };

  it("fills defaults when there is no live row", () => {
    const [row] = scenarioRowsToRiskRows([slim], []);
    expect(row).toEqual({ ...slim, reason: "NONE", drivers: [], updated_at: "" });
  });

  it("borrows reason/drivers/updated_at from the live row but keeps scenario tier and score", () => {
    const live = {
      ...slim,
      tier: "NORMAL",
      score: 0.1,
      reason: "RIVER_LEVEL",
      drivers: ["Chaktomuk 8.2 m"],
      updated_at: "2026-12-02T03:00:00Z",
    } as CommuneRiskRow;
    const [row] = scenarioRowsToRiskRows([slim], [live]);
    expect(row.tier).toBe("DANGER");
    expect(row.score).toBe(0.9);
    expect(row.reason).toBe("RIVER_LEVEL");
    expect(row.drivers).toEqual(["Chaktomuk 8.2 m"]);
    expect(row.updated_at).toBe("2026-12-02T03:00:00Z");
  });

  it("keeps fields an older server still sends", () => {
    const full = { ...slim, reason: "RAIN", drivers: ["x"], updated_at: "t" };
    const [row] = scenarioRowsToRiskRows([full], []);
    expect(row.reason).toBe("RAIN");
    expect(row.drivers).toEqual(["x"]);
  });
});

describe("buildScenarioRequest (toolbar)", () => {
  it("allows negative station deltas down to -5 and omits zero", () => {
    expect(
      buildScenarioRequest({ stationId: "014501", stationDeltaM: -8, province: "Kandal", rainDeltaMm: 0 }),
    ).toEqual({ station_deltas_m: { "014501": -5 }, province_rain_deltas_mm: {} });
    expect(
      buildScenarioRequest({ stationId: "014501", stationDeltaM: 0, province: null, rainDeltaMm: 40 }),
    ).toEqual({ station_deltas_m: {}, province_rain_deltas_mm: {} });
  });
});
