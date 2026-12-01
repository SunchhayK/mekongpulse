import { afterEach, describe, expect, it } from "bun:test";
import { api, type SatelliteOpinion } from "../api";
import { agreementTone, localizedSummaries } from "../satellite-opinion";
import en from "../../messages/en.json";
import km from "../../messages/km.json";

const opinion: SatelliteOpinion = {
  commune_code: "030101",
  agreement: "more_water_than_predicted",
  observed_change_summary_en: "New dark water covers the eastern rice fields.",
  observed_change_summary_kh: "ទឹកថ្មីគ្របដណ្តប់វាលស្រែខាងកើត។",
  confidence: "high",
  caveats: [],
  official_risk_tier: "NORMAL",
  sar_scene_date: "2026-11-27",
  baseline_label: "2026-01-01 to 2026-04-15 dry-season median",
  model: "gemini-3.8-flash",
  cached: false,
  generated_at: "2026-12-01T00:00:00Z",
};

describe("satellite opinion helpers", () => {
  it("maps each agreement to a badge tone", () => {
    expect(agreementTone("consistent")).toBe("ok");
    expect(agreementTone("more_water_than_predicted")).toBe("alert");
    expect(agreementTone("less_water_than_predicted")).toBe("info");
    expect(agreementTone("inconclusive")).toBe("muted");
  });

  it("puts the viewer's language first and keeps both summaries", () => {
    expect(localizedSummaries(opinion, "km")).toEqual([
      { lang: "km", text: opinion.observed_change_summary_kh },
      { lang: "en", text: opinion.observed_change_summary_en },
    ]);
    expect(localizedSummaries(opinion, "en").map((s) => s.lang)).toEqual(["en", "km"]);
  });

  it("has a translated label for every agreement and confidence in both locales", () => {
    for (const messages of [en, km]) {
      const card = messages.Satellite.opinion;
      for (const agreement of [
        "consistent",
        "more_water_than_predicted",
        "less_water_than_predicted",
        "inconclusive",
      ] as const) {
        expect(card.agreement[agreement]).toBeTruthy();
      }
      for (const level of ["low", "medium", "high"] as const) {
        expect(card.confidenceLevels[level]).toBeTruthy();
      }
      expect(card.notOfficial).toBeTruthy();
    }
    expect(km.Satellite.opinion.notOfficial).toMatch(/[ក-៿]/);
  });
});

describe("api.satelliteOpinion", () => {
  const originalFetch = globalThis.fetch;
  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it("GETs the opinion endpoint for the commune", async () => {
    const urls: string[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      urls.push(String(input));
      return new Response(JSON.stringify(opinion), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }) as typeof fetch;

    const body = await api.satelliteOpinion("030101");

    expect(urls[0].endsWith("/api/v1/communes/030101/satellite/opinion")).toBe(true);
    expect(body.agreement).toBe("more_water_than_predicted");
  });
});
