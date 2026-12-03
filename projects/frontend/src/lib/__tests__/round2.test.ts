import { afterEach, describe, expect, it } from "bun:test";
import { api, type ChannelInfo, type SatelliteOpinion, type TelemetryCoverage } from "../api";
import { offlineGaugeSummary } from "../coverage-utils";
import { showForecastBadge } from "../risk-list-utils";
import { visualReadout } from "../satellite-opinion";
import { exerciseApproveEnabled } from "../watch-utils";
import en from "../../messages/en.json";
import km from "../../messages/km.json";

type Json = { [key: string]: unknown };

function keyPaths(obj: Json, prefix = ""): string[] {
  return Object.entries(obj).flatMap(([key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key;
    return value !== null && typeof value === "object" && !Array.isArray(value)
      ? keyPaths(value as Json, path)
      : [path];
  });
}

const originalFetch = globalThis.fetch;

function captureFetch(payload: unknown): { url: string; body: string | null }[] {
  const calls: { url: string; body: string | null }[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), body: typeof init?.body === "string" ? init.body : null });
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  }) as typeof fetch;
  return calls;
}

afterEach(() => {
  globalThis.fetch = originalFetch;
});

describe("i18n messages", () => {
  it("keeps en.json and km.json in 1:1 key parity", () => {
    expect(keyPaths(km as Json).sort()).toEqual(keyPaths(en as Json).sort());
  });

  it("labels the NORMAL tier 'Below alarm', never 'Safe'", () => {
    expect(en.Tier.NORMAL).toBe("Below alarm");
    expect(km.Tier.NORMAL).not.toBe("សុវត្ថិភាព");
    expect(km.Tier.NORMAL).toBe(km.Summary.belowAlarm);
    for (const text of [en.Hero.allClear, en.Summary.empty, en.Commune.statusSummary.NORMAL]) {
      expect(text.toLowerCase()).not.toContain("safe");
    }
  });

  it("has every new Round 2 label in Khmer script", () => {
    for (const text of [
      km.Watch.approveExercise,
      km.Watch.exerciseBadge,
      km.Satellite.opinion.blindMode,
      km.Satellite.opinion.seasonalRecession,
      km.Hero.offlineGauges,
    ]) {
      expect(text).toMatch(/[ក-៿]/);
    }
    expect(km.Satellite.opinion.blindMode).toBe("ពិនិត្យរ៉ាដាដោយឯករាជ្យ");
  });
});

describe("forecast badge", () => {
  it("is hidden for a NORMAL or missing forecast and shown for elevated ones", () => {
    expect(showForecastBadge("NORMAL")).toBe(false);
    expect(showForecastBadge(null)).toBe(false);
    expect(showForecastBadge(undefined)).toBe(false);
    expect(showForecastBadge("ADVISORY")).toBe(true);
    expect(showForecastBadge("WARNING")).toBe(true);
    expect(showForecastBadge("DANGER")).toBe(true);
  });
});

describe("watch inbox exercise approval", () => {
  const channel: ChannelInfo = { configured: true, channel_label: "Demo", join_url: null };

  it("enables 'Approve → Exercise' only when the exercise channel is configured", () => {
    expect(exerciseApproveEnabled(null)).toBe(false);
    expect(exerciseApproveEnabled(channel)).toBe(false);
    expect(exerciseApproveEnabled({ ...channel, exercise_channel_configured: false })).toBe(false);
    expect(exerciseApproveEnabled({ ...channel, exercise_channel_configured: true })).toBe(true);
  });

  it("sends target: exercise to the approve endpoint", async () => {
    const calls = captureFetch({ run: { id: "run-1", exercise: true } });
    const { run } = await api.approveRun("tok", "run-1", undefined, undefined, {
      target: "exercise",
    });
    expect(calls[0].url.endsWith("/api/v1/watch/runs/run-1/approve")).toBe(true);
    expect(JSON.parse(calls[0].body ?? "{}")).toEqual({ target: "exercise" });
    expect(run.exercise).toBe(true);
  });

  it("keeps the public approve body unchanged", async () => {
    const calls = captureFetch({ run: { id: "run-1" } });
    await api.approveRun("tok", "run-1", "ខ្មែរ");
    expect(JSON.parse(calls[0].body ?? "{}")).toEqual({ khmer_text: "ខ្មែរ" });
  });
});

describe("satellite opinion blind SAR fields", () => {
  const base: SatelliteOpinion = {
    commune_code: "080207",
    agreement: "consistent",
    observed_change_summary_en: "New water in the east.",
    observed_change_summary_kh: "ទឹកថ្មីខាងកើត។",
    confidence: "medium",
    caveats: [],
    official_risk_tier: "WARNING",
    sar_scene_date: "2026-11-27",
    baseline_label: null,
    model: "gemini",
    cached: false,
    generated_at: "2026-12-01T00:00:00Z",
  };

  it("returns extent, new-water band and quadrants for the metadata line", () => {
    expect(
      visualReadout({
        ...base,
        blind_mode: true,
        visual_flood_extent: "moderate",
        estimated_new_water_band: "10-25%",
        visual_change_quadrants: ["east", "southeast"],
      }),
    ).toEqual({ extent: "moderate", newWaterBand: "10-25%", quadrants: ["east", "southeast"] });
  });

  it("omits the line without readings and drops an unknown band", () => {
    expect(visualReadout(base)).toBeNull();
    expect(
      visualReadout({ ...base, visual_change_quadrants: ["center"], estimated_new_water_band: "unknown" }),
    ).toEqual({ extent: null, newWaterBand: null, quadrants: ["center"] });
  });

  it("has a label for every extent and direction the inspector can return", () => {
    for (const messages of [en, km]) {
      const card = messages.Satellite.opinion;
      for (const extent of ["none", "localized", "moderate", "widespread", "inconclusive"] as const) {
        expect(card.extent[extent]).toBeTruthy();
      }
      for (const dir of [
        "north", "south", "east", "west", "northeast", "northwest", "southeast", "southwest", "center",
      ] as const) {
        expect(card.directions[dir]).toBeTruthy();
      }
    }
  });

  it("passes scene_date and replay_tier as query params", async () => {
    const calls = captureFetch(base);
    await api.satelliteOpinion("080207", { sceneDate: "2026-10-01", replayTier: "DANGER" });
    expect(calls[0].url).toContain("/api/v1/communes/080207/satellite/opinion?");
    expect(calls[0].url).toContain("scene_date=2026-10-01");
    expect(calls[0].url).toContain("replay_tier=DANGER");
  });
});

describe("offline gauge coverage", () => {
  const coverage: TelemetryCoverage = {
    total_communes: 1661,
    scored_communes: 1423,
    stations_total: 6,
    stations_online: 5,
    offline_stations: [
      { station_id: "020106", name: "Kampong Luong", last_recorded_at: null, source: null },
    ],
  };

  it("names offline stations and the withheld commune count", () => {
    expect(offlineGaugeSummary(coverage)).toEqual({
      stationNames: "Kampong Luong",
      withheldCommunes: 238,
    });
  });

  it("is null when no gauge is offline or coverage is unavailable", () => {
    expect(offlineGaugeSummary(null)).toBeNull();
    expect(offlineGaugeSummary({ ...coverage, offline_stations: [] })).toBeNull();
  });

  it("GETs the coverage endpoint", async () => {
    const calls = captureFetch(coverage);
    const body = await api.telemetryCoverage();
    expect(calls[0].url.endsWith("/api/v1/telemetry/coverage")).toBe(true);
    expect(body.stations_online).toBe(5);
  });
});
