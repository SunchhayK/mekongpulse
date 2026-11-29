import { afterEach, beforeEach, describe, expect, it } from "bun:test";
import { api, request, setRequestTimeoutMs, DEFAULT_REQUEST_TIMEOUT_MS } from "../api";

interface CapturedCall {
  url: string;
  init?: RequestInit;
}

const originalFetch = globalThis.fetch;
const originalWindow = (globalThis as { window?: unknown }).window;

function readHeader(headers: HeadersInit | undefined, name: string): string | null {
  if (!headers) return null;
  return new Headers(headers).get(name);
}

describe("api client rural 3G behavior", () => {
  let calls: CapturedCall[];
  let dispatchedEvents: string[];

  beforeEach(() => {
    calls = [];
    dispatchedEvents = [];
    setRequestTimeoutMs(DEFAULT_REQUEST_TIMEOUT_MS);

    const fakeWindow = {
      dispatchEvent(event: Event) {
        dispatchedEvents.push(event.type);
        return true;
      },
    };
    (globalThis as { window?: unknown }).window = fakeWindow;
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    setRequestTimeoutMs(DEFAULT_REQUEST_TIMEOUT_MS);
    if (originalWindow === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      (globalThis as { window?: unknown }).window = originalWindow;
    }
  });

  it("omits content-type header on GET requests (health, stations, riskMap)", async () => {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      return new Response(JSON.stringify([]), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }) as typeof fetch;

    await api.health();
    await api.stations();
    await api.riskMap();

    expect(calls).toHaveLength(3);
    for (const call of calls) {
      expect(readHeader(call.init?.headers, "content-type")).toBeNull();
    }
  });

  it("sends content-type: application/json on POST requests (assess)", async () => {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      return new Response(JSON.stringify({ commune_code: "120101" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }) as typeof fetch;

    await api.assess("120101", "FLOWERING", { withAudio: false });

    expect(calls).toHaveLength(1);
    expect(calls[0].init?.method).toBe("POST");
    expect(readHeader(calls[0].init?.headers, "content-type")).toBe("application/json");
  });

  it("aborts hung fetches after timeout via AbortController", async () => {
    let observedSignal: AbortSignal | null | undefined;
    globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      observedSignal = init?.signal;
      return new Promise<Response>((_resolve, reject) => {
        if (init?.signal?.aborted) {
          reject(init.signal.reason ?? new Error("Aborted"));
          return;
        }
        init?.signal?.addEventListener("abort", () => {
          reject(init.signal?.reason ?? new Error("Aborted"));
        });
      });
    }) as typeof fetch;

    const started = Date.now();
    await expect(request("/api/v1/health", { timeoutMs: 40 })).rejects.toThrow();
    const elapsed = Date.now() - started;

    expect(observedSignal).toBeDefined();
    expect(observedSignal?.aborted).toBe(true);
    expect(elapsed).toBeLessThan(1000);
  });

  it("dispatches mekongpulse:online-live on live responses and offline-cache on cached responses", async () => {
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      })) as typeof fetch;

    await api.health();
    expect(dispatchedEvents).toEqual(["mekongpulse:online-live"]);

    dispatchedEvents = [];
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: {
          "content-type": "application/json",
          "X-MekongPulse-Offline-Cache": "1",
        },
      })) as typeof fetch;

    await api.health();
    expect(dispatchedEvents).toEqual(["mekongpulse:offline-cache"]);
  });
});
