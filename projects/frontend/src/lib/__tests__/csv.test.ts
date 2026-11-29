import { describe, expect, test } from "bun:test";
import type { CommuneRiskRow } from "../api";
import { riskRegisterCsv, toCsv } from "../csv";

function makeRow(overrides: Partial<CommuneRiskRow> = {}): CommuneRiskRow {
  return {
    commune_code: "080401",
    commune_name_kh: "កោះធំ",
    commune_name_en: "Koh Thom",
    province: "Kandal",
    lat: 11.1234,
    lng: 105.0567,
    tier: "WARNING",
    score: 72,
    reason: "River rising rapidly near gauge",
    lead_time_hours: 18,
    drivers: ["river_above_alarm", "heavy_rain_48h"],
    station_id: "033402",
    station_level_m: 7.45,
    estimated: false,
    forecast_tier: "DANGER",
    forecast_lead_days: 3,
    confidence_score: 84,
    updated_at: "2026-11-29T07:00:00Z",
    ...overrides,
  };
}

describe("toCsv", () => {
  test("prefixes UTF-8 BOM and preserves Khmer Unicode text", () => {
    const csv = toCsv([
      ["commune_name_kh", "commune_name_en"],
      ["កោះធំ", "Koh Thom"],
      ["ព្រែកដំបូក", "Preaek Dambouk"],
    ]);

    expect(csv.startsWith("\ufeff")).toBe(true);
    expect(csv).toContain("កោះធំ,Koh Thom");
    expect(csv).toContain("ព្រែកដំបូក,Preaek Dambouk");
  });

  test("neutralizes CSV formula injection prefixes (=, +, -, @, \\t, \\r)", () => {
    const csv = toCsv([
      [
        "=CMD|' /C calc'!A0",
        "+2+3",
        "-2+3",
        "@SUM(1+1)",
        "\t=1+1",
        "\r=1+1",
      ],
    ]);

    const body = csv.replace(/^\ufeff/, "");
    expect(body).toContain("'=CMD|' /C calc'!A0");
    expect(body).toContain("'+2+3");
    expect(body).toContain("'-2+3");
    expect(body).toContain("'@SUM(1+1)");
    expect(body).toContain("'\t=1+1");
    expect(body).toContain("\"'\\r=1+1\"".replace("\\r", "\r"));
  });

  test("safely quotes formula payloads containing commas and double quotes", () => {
    const csv = toCsv([['=HYPERLINK("http://evil.example","Click")']]);
    const body = csv.replace(/^\ufeff/, "");
    expect(body).toBe('"\'=HYPERLINK(""http://evil.example"",""Click"")"');
  });
});

describe("riskRegisterCsv", () => {
  test("includes forecast_tier, forecast_lead_days, confidence_score, reason, and drivers columns", () => {
    const row = makeRow({
      reason: "=SUM(A1:A2), rising fast",
      drivers: ["river_above_alarm", "+rain_spike"],
    });
    const csv = riskRegisterCsv([row]);

    expect(csv.startsWith("\ufeff")).toBe(true);
    const [headerLine, dataLine] = csv.slice(1).split("\r\n");
    const headers = headerLine.split(",");

    expect(headers).toContain("forecast_tier");
    expect(headers).toContain("forecast_lead_days");
    expect(headers).toContain("confidence_score");
    expect(headers).toContain("reason");
    expect(headers).toContain("drivers");

    expect(dataLine).toContain("DANGER");
    expect(dataLine).toContain("3");
    expect(dataLine).toContain("84");
    expect(dataLine).toContain('"\'=SUM(A1:A2), rising fast"');
    expect(dataLine).toContain("river_above_alarm; +rain_spike");
    expect(dataLine).toContain("កោះធំ");
  });

  test("handles missing optional forecast fields cleanly", () => {
    const row = makeRow({
      forecast_tier: null,
      forecast_lead_days: null,
      confidence_score: null,
      drivers: [],
      reason: "",
    });
    const csv = riskRegisterCsv([row]);
    const lines = csv.slice(1).split("\r\n");
    expect(lines).toHaveLength(2);
    expect(lines[1]).toContain("080401");
  });
});
