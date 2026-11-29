/* MekongPulse lightweight PWA service worker.
 *
 * Caching strategy for rural 3G/4G resilience:
 * - App shell & static Next.js chunks: cache-first / network-first navigation fallback
 * - Commune risk, search, alerts, evidence, and assess API responses: network-first with cache fallback
 * - Spoken Khmer MP3 bulletins (/audio/* and GCS/CDN *.mp3): cache-first with bounded eviction
 */

const CACHE_VERSION = "v3";
const SHELL_CACHE = `mekongpulse-shell-${CACHE_VERSION}`;
const DATA_CACHE = `mekongpulse-data-${CACHE_VERSION}`;
const AUDIO_CACHE = `mekongpulse-audio-${CACHE_VERSION}`;
const ACTIVE_CACHES = new Set([SHELL_CACHE, DATA_CACHE, AUDIO_CACHE]);

const MAX_DATA_ENTRIES = 120;
const MAX_AUDIO_ENTRIES = 30;

const SHELL_URLS = [
  "/km/",
  "/en/",
  "/km/commune/",
  "/en/commune/",
  "/km/assistant/",
  "/en/assistant/",
  "/manifest.webmanifest",
  "/icon.svg",
  "/icon-192.png",
];

function isAudioRequest(url) {
  return (
    url.pathname.startsWith("/audio/") ||
    url.pathname.toLowerCase().endsWith(".mp3")
  );
}

function isCacheableGetApi(url) {
  const path = url.pathname;
  return (
    path.startsWith("/api/v1/communes/risk-map") ||
    path === "/api/v1/communes/search" ||
    /^\/api\/v1\/communes\/[^/]+\/(evidence|reports)$/.test(path) ||
    path.startsWith("/api/v1/telemetry/") ||
    path === "/api/v1/alerts/log" ||
    path === "/api/v1/health"
  );
}

function isAssessPost(request, url) {
  return (
    request.method === "POST" &&
    /^\/api\/v1\/communes\/[^/]+\/assess$/.test(url.pathname)
  );
}

function buildAssessCacheKey(url, body, origin) {
  const stageKey =
    body && typeof body.crop_stage === "string" && body.crop_stage.trim()
      ? body.crop_stage.trim()
      : "default";
  const cropTypeKey =
    body && typeof body.crop_type === "string" && body.crop_type.trim()
      ? body.crop_type.trim()
      : "default";
  const withAudioKey =
    body && typeof body.with_audio === "boolean"
      ? String(body.with_audio)
      : "true";
  const resolvedOrigin =
    origin ||
    (typeof self !== "undefined" && self.location
      ? self.location.origin
      : "https://mekongpulse.local");
  const params = new URLSearchParams({
    stage: stageKey,
    crop_type: cropTypeKey,
    with_audio: withAudioKey,
  });
  return `${resolvedOrigin}/__sw_cache__${url.pathname}?${params.toString()}`;
}

function withOfflineHeader(response) {
  const headers = new Headers(response.headers);
  headers.set("X-MekongPulse-Offline-Cache", "1");
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

async function trimCache(cache, maxEntries) {
  if (!cache || !Number.isFinite(maxEntries) || maxEntries < 1) return 0;
  const keys = await cache.keys();
  if (keys.length <= maxEntries) return 0;
  const overflow = keys.length - maxEntries;
  let deleted = 0;
  for (let i = 0; i < overflow; i += 1) {
    const ok = await cache.delete(keys[i]);
    if (ok !== false) deleted += 1;
  }
  return deleted;
}

async function putWithEviction(cache, key, response, maxEntries) {
  await cache.delete(key).catch(() => undefined);
  await cache.put(key, response);
  if (maxEntries) {
    await trimCache(cache, maxEntries);
  }
}

async function cacheFirst(request, cacheName, maxEntries) {
  const cache = await caches.open(cacheName);
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response && (response.ok || response.type === "opaque")) {
    putWithEviction(cache, request, response.clone(), maxEntries).catch(
      () => undefined,
    );
  }
  return response;
}

async function networkFirstData(request) {
  const cache = await caches.open(DATA_CACHE);
  try {
    const response = await fetch(request);
    if (response.ok) {
      putWithEviction(
        cache,
        request,
        response.clone(),
        MAX_DATA_ENTRIES,
      ).catch(() => undefined);
    }
    return response;
  } catch (err) {
    const cached = await cache.match(request);
    if (cached) return withOfflineHeader(cached);
    throw err;
  }
}

async function networkFirstAssess(request, url) {
  const cache = await caches.open(DATA_CACHE);
  let body = null;
  try {
    const cloned = request.clone();
    body = await cloned.json();
  } catch {
    // ignore body parse errors
  }
  const cacheKey = new Request(buildAssessCacheKey(url, body), {
    method: "GET",
  });

  try {
    const response = await fetch(request);
    if (response.ok) {
      putWithEviction(
        cache,
        cacheKey,
        response.clone(),
        MAX_DATA_ENTRIES,
      ).catch(() => undefined);
    }
    return response;
  } catch (err) {
    const cached = await cache.match(cacheKey);
    if (cached) return withOfflineHeader(cached);
    throw err;
  }
}

async function networkFirstNavigation(request) {
  const cache = await caches.open(SHELL_CACHE);
  try {
    const response = await fetch(request);
    if (response.ok) {
      cache.put(request, response.clone()).catch(() => undefined);
    }
    return response;
  } catch {
    const exact = await cache.match(request, { ignoreSearch: true });
    if (exact) return exact;
    const url = new URL(request.url);
    const isEn = url.pathname.startsWith("/en/") || url.pathname === "/en";
    if (url.pathname.includes("/commune")) {
      const communeShell = isEn
        ? (await cache.match("/en/commune/")) || (await cache.match("/km/commune/"))
        : (await cache.match("/km/commune/")) || (await cache.match("/en/commune/"));
      if (communeShell) return communeShell;
    }
    if (url.pathname.includes("/assistant")) {
      const assistantShell = isEn
        ? (await cache.match("/en/assistant/")) || (await cache.match("/km/assistant/"))
        : (await cache.match("/km/assistant/")) || (await cache.match("/en/assistant/"));
      if (assistantShell) return assistantShell;
    }
    return (
      (isEn ? await cache.match("/en/") : await cache.match("/km/")) ||
      (await cache.match("/km/")) ||
      (await cache.match("/en/")) ||
      new Response("Offline", { status: 503, statusText: "Offline" })
    );
  }
}

if (typeof self !== "undefined" && typeof self.addEventListener === "function") {
  self.addEventListener("install", (event) => {
    event.waitUntil(
      caches
        .open(SHELL_CACHE)
        .then((cache) =>
          Promise.allSettled(
            SHELL_URLS.map((url) =>
              fetch(url)
                .then((res) => {
                  if (res.ok) return cache.put(url, res);
                })
                .catch(() => undefined),
            ),
          ),
        )
        .then(() => self.skipWaiting()),
    );
  });

  self.addEventListener("activate", (event) => {
    event.waitUntil(
      caches
        .keys()
        .then((keys) =>
          Promise.all(
            keys
              .filter((key) => !ACTIVE_CACHES.has(key))
              .map((key) => caches.delete(key)),
          ),
        )
        .then(() => self.clients.claim()),
    );
  });

  self.addEventListener("fetch", (event) => {
    const { request } = event;
    const url = new URL(request.url);

    if (url.protocol !== "http:" && url.protocol !== "https:") return;

    if (isAssessPost(request, url)) {
      event.respondWith(networkFirstAssess(request, url));
      return;
    }

    if (request.method !== "GET") return;

    if (isAudioRequest(url)) {
      event.respondWith(cacheFirst(request, AUDIO_CACHE, MAX_AUDIO_ENTRIES));
      return;
    }

    if (isCacheableGetApi(url)) {
      event.respondWith(networkFirstData(request));
      return;
    }

    if (
      url.origin === self.location.origin &&
      url.pathname.startsWith("/_next/static/")
    ) {
      event.respondWith(cacheFirst(request, SHELL_CACHE));
      return;
    }

    if (request.mode === "navigate") {
      event.respondWith(networkFirstNavigation(request));
    }
  });
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    CACHE_VERSION,
    SHELL_CACHE,
    DATA_CACHE,
    AUDIO_CACHE,
    SHELL_URLS,
    MAX_DATA_ENTRIES,
    MAX_AUDIO_ENTRIES,
    isAudioRequest,
    isCacheableGetApi,
    isAssessPost,
    buildAssessCacheKey,
    withOfflineHeader,
    trimCache,
    putWithEviction,
    cacheFirst,
    networkFirstData,
    networkFirstAssess,
    networkFirstNavigation,
  };
}
