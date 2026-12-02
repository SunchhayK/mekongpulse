import { afterEach, describe, expect, it } from "bun:test";
import { api, API_BASE, type AdvisorScenarioPayload, type ScenarioResult } from "../api";
import {
  buildScenarioMapHref,
  consumePendingScenario,
  formatAudioDeliverySeconds,
  parseScenarioQuery,
  PENDING_SCENARIO_STORAGE_KEY,
  savePendingScenario,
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
    expect(href).toBe("/?mode=scenario&province=Kandal&rain=50");
    expect(parseScenarioQuery(href.slice(1)).request).toEqual({
      station_deltas_m: {},
      province_rain_deltas_mm: { Kandal: 50 },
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
      station_deltas_m: { "014901": 6 },
      province_rain_deltas_mm: {},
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
