import { describe, expect, it } from "bun:test";
import path from "node:path";
import { fileURLToPath } from "node:url";

interface FakeCache {
  store: Map<string, Response>;
  match(req: string | Request): Promise<Response | undefined>;
  put(req: string | Request, res: Response): Promise<void>;
  delete(req: string | Request): Promise<boolean>;
  keys(): Promise<Request[]>;
}

function createFakeCache(): FakeCache {
  const store = new Map<string, Response>();
  const keyOf = (req: string | Request) => (typeof req === "string" ? req : req.url);
  return {
    store,
    async match(req: string | Request) {
      return store.get(keyOf(req));
    },
    async put(req: string | Request, res: Response) {
      store.set(keyOf(req), res);
    },
    async delete(req: string | Request) {
      return store.delete(keyOf(req));
    },
    async keys() {
      return Array.from(store.keys()).map((url) => new Request(url));
    },
  };
}

interface SwModule {
  CACHE_VERSION: string;
  SHELL_URLS: string[];
  MAX_DATA_ENTRIES: number;
  MAX_AUDIO_ENTRIES: number;
  isCacheableGetApi(url: URL): boolean;
  buildAssessCacheKey(
    url: URL,
    body: { crop_stage?: string; crop_type?: string; with_audio?: boolean } | null,
    origin?: string,
  ): string;
  trimCache(cache: FakeCache, maxEntries: number): Promise<number>;
  putWithEviction(
    cache: FakeCache,
    key: string | Request,
    response: Response,
    maxEntries: number,
  ): Promise<void>;
  networkFirstNavigation(request: Request): Promise<Response>;
}

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const SW_PATH = path.resolve(THIS_DIR, "../../../public/sw.js");

function loadSw(): SwModule {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  return require(SW_PATH) as SwModule;
}

describe("service worker (public/sw.js) rural 3G caching", () => {
  it("bumps CACHE_VERSION to v3 and precaches assistant routes", () => {
    const sw = loadSw();
    expect(sw.CACHE_VERSION).toBe("v3");
    expect(sw.SHELL_URLS).toContain("/km/assistant/");
    expect(sw.SHELL_URLS).toContain("/en/assistant/");
  });

  it("caches alerts log and commune search GET API routes", () => {
    const sw = loadSw();
    expect(sw.isCacheableGetApi(new URL("https://api.example/api/v1/alerts/log?limit=50"))).toBe(
      true,
    );
    expect(
      sw.isCacheableGetApi(new URL("https://api.example/api/v1/communes/search?q=koh")),
    ).toBe(true);
    expect(sw.isCacheableGetApi(new URL("https://api.example/api/v1/communes/risk-map"))).toBe(
      true,
    );
    expect(sw.isCacheableGetApi(new URL("https://api.example/api/v1/watch/runs"))).toBe(false);
  });

  it("distinguishes with_audio and crop_type in POST /assess cache keys", () => {
    const sw = loadSw();
    const url = new URL("https://api.example/api/v1/communes/080401/assess");

    const textOnlyKey = sw.buildAssessCacheKey(
      url,
      { crop_stage: "FLOWERING", crop_type: "rice", with_audio: false },
      "https://app.example",
    );
    const withAudioKey = sw.buildAssessCacheKey(
      url,
      { crop_stage: "FLOWERING", crop_type: "rice", with_audio: true },
      "https://app.example",
    );
    const otherCropKey = sw.buildAssessCacheKey(
      url,
      { crop_stage: "FLOWERING", crop_type: "vegetable", with_audio: true },
      "https://app.example",
    );

    expect(textOnlyKey).not.toBe(withAudioKey);
    expect(withAudioKey).not.toBe(otherCropKey);
    expect(textOnlyKey).toContain("with_audio=false");
    expect(withAudioKey).toContain("with_audio=true");
    expect(otherCropKey).toContain("crop_type=vegetable");
  });

  it("evicts oldest entries past the max entry limit", async () => {
    const sw = loadSw();
    expect(sw.MAX_DATA_ENTRIES).toBeGreaterThan(0);
    expect(sw.MAX_AUDIO_ENTRIES).toBeGreaterThan(0);

    const cache = createFakeCache();
    await sw.putWithEviction(cache, "https://app.example/a", new Response("a"), 2);
    await sw.putWithEviction(cache, "https://app.example/b", new Response("b"), 2);
    await sw.putWithEviction(cache, "https://app.example/c", new Response("c"), 2);

    const remaining = (await cache.keys()).map((r) => r.url);
    expect(remaining).toEqual(["https://app.example/b", "https://app.example/c"]);
  });

  it("falls back to locale assistant shell on offline navigation", async () => {
    const sw = loadSw();
    const shellCache = createFakeCache();
    await shellCache.put("/km/assistant/", new Response("km-assistant-shell", { status: 200 }));
    await shellCache.put("/en/assistant/", new Response("en-assistant-shell", { status: 200 }));

    const prevFetch = globalThis.fetch;
    const prevCaches = (globalThis as { caches?: unknown }).caches;
    try {
      globalThis.fetch = (async () => {
        throw new Error("Offline");
      }) as typeof fetch;
      (globalThis as { caches?: unknown }).caches = {
        async open() {
          return shellCache;
        },
      };

      const kmRes = await sw.networkFirstNavigation(
        new Request("https://app.example/km/assistant?code=080401"),
      );
      expect(await kmRes.text()).toBe("km-assistant-shell");

      const enRes = await sw.networkFirstNavigation(
        new Request("https://app.example/en/assistant?code=080401"),
      );
      expect(await enRes.text()).toBe("en-assistant-shell");
    } finally {
      globalThis.fetch = prevFetch;
      if (prevCaches === undefined) {
        delete (globalThis as { caches?: unknown }).caches;
      } else {
        (globalThis as { caches?: unknown }).caches = prevCaches;
      }
    }
  });
});
