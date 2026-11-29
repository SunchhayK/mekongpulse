import { describe, expect, it } from "bun:test";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { CommuneRiskRow } from "../api";
import { defaultBasemap, searchCommunesLocally } from "../pwa-utils";

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_ROOT = path.resolve(THIS_DIR, "../../..");
const PUBLIC_DIR = path.join(FRONTEND_ROOT, "public");
const MANIFEST_PATH = path.join(PUBLIC_DIR, "manifest.webmanifest");
const LAYOUT_PATH = path.join(FRONTEND_ROOT, "src/app/[locale]/layout.tsx");

function readPngDimensions(filePath: string): { width: number; height: number } {
  const buf = fs.readFileSync(filePath);
  const pngSignature = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
  for (let i = 0; i < pngSignature.length; i += 1) {
    if (buf[i] !== pngSignature[i]) {
      throw new Error(`Invalid PNG signature in ${filePath}`);
    }
  }
  return {
    width: buf.readUInt32BE(16),
    height: buf.readUInt32BE(20),
  };
}

const SAMPLE_ROWS: CommuneRiskRow[] = [
  {
    commune_code: "080401",
    commune_name_kh: "កោះធំ ខ",
    commune_name_en: "Koh Thom Kha",
    province: "Kandal",
    lat: 11.12,
    lng: 105.05,
    tier: "WARNING",
    score: 68,
    reason: "Rising Bassac gauge",
    lead_time_hours: 18,
    drivers: [],
    station_id: "koh_khel",
    station_level_m: 7.4,
    estimated: false,
    updated_at: "2026-11-29T00:00:00Z",
  },
  {
    commune_code: "100201",
    commune_name_kh: "ក្រចេះ",
    commune_name_en: "Kracheh",
    province: "Kratie",
    lat: 12.48,
    lng: 106.02,
    tier: "ADVISORY",
    score: 42,
    reason: "Elevated Mekong flow",
    lead_time_hours: 36,
    drivers: [],
    station_id: "kratie",
    station_level_m: 19.5,
    estimated: false,
    updated_at: "2026-11-29T00:00:00Z",
  },
];

describe("PWA manifest, icons, and rural 3G offline helpers", () => {
  it("lists valid 192x192 and 512x512 PNG icons on disk and aligns theme color with layout.tsx", () => {
    const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, "utf8")) as {
      theme_color: string;
      icons: Array<{ src: string; sizes: string; type: string }>;
    };

    const icon192 = manifest.icons.find(
      (i) => i.sizes === "192x192" && i.type === "image/png",
    );
    const icon512 = manifest.icons.find(
      (i) => i.sizes === "512x512" && i.type === "image/png",
    );

    expect(icon192).toBeDefined();
    expect(icon512).toBeDefined();

    const path192 = path.join(PUBLIC_DIR, icon192!.src.replace(/^\//, ""));
    const path512 = path.join(PUBLIC_DIR, icon512!.src.replace(/^\//, ""));

    expect(fs.existsSync(path192)).toBe(true);
    expect(fs.existsSync(path512)).toBe(true);
    expect(readPngDimensions(path192)).toEqual({ width: 192, height: 192 });
    expect(readPngDimensions(path512)).toEqual({ width: 512, height: 512 });

    const layoutSrc = fs.readFileSync(LAYOUT_PATH, "utf8");
    const themeColorMatch = layoutSrc.match(/themeColor:\s*["']([^"']+)["']/);
    expect(themeColorMatch).toBeDefined();
    expect(themeColorMatch?.[1]).toBe(manifest.theme_color);
  });

  it("selects light basemap when Save-Data is enabled and hybrid otherwise", () => {
    expect(defaultBasemap(true)).toBe("light");
    expect(defaultBasemap(false)).toBe("hybrid");
  });

  it("matches cached riskRows locally by English name, Khmer name, province, and code", () => {
    const byEn = searchCommunesLocally(SAMPLE_ROWS, "koh thom");
    expect(byEn).toHaveLength(1);
    expect(byEn[0].commune_code).toBe("080401");
    expect(byEn[0].name_kh).toBe("កោះធំ ខ");
    expect(byEn[0].province_en).toBe("Kandal");

    const byKh = searchCommunesLocally(SAMPLE_ROWS, "ក្រចេះ");
    expect(byKh).toHaveLength(1);
    expect(byKh[0].commune_code).toBe("100201");

    const byProvince = searchCommunesLocally(SAMPLE_ROWS, "kandal");
    expect(byProvince).toHaveLength(1);
    expect(byProvince[0].commune_code).toBe("080401");

    const byCode = searchCommunesLocally(SAMPLE_ROWS, "100201");
    expect(byCode).toHaveLength(1);
    expect(byCode[0].name_en).toBe("Kracheh");

    expect(searchCommunesLocally(SAMPLE_ROWS, "nonexistent")).toHaveLength(0);
  });
});
