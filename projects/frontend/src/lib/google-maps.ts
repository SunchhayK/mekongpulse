import { importLibrary, setOptions } from "@googlemaps/js-api-loader";

const API_KEY = process.env.NEXT_PUBLIC_GOOGLE_MAPS_API_KEY?.trim() ?? "";

export function getGoogleMapsApiKey(): string {
  return API_KEY;
}

// Muted light "river lab" roadmap style tuned to the Byte Lab palette
// (--map-bg: #f7fafd, --mist: #eef2f7, --navy: #213a63, --slate: #526079).
export const LIGHT_RIVER_LAB_STYLES: google.maps.MapTypeStyle[] = [
  { elementType: "geometry", stylers: [{ color: "#f4f7fb" }] },
  { elementType: "labels.icon", stylers: [{ visibility: "off" }] },
  { elementType: "labels.text.fill", stylers: [{ color: "#526079" }] },
  { elementType: "labels.text.stroke", stylers: [{ color: "#ffffff" }, { weight: 3 }] },
  {
    featureType: "administrative.country",
    elementType: "geometry.stroke",
    stylers: [{ color: "#94a3b8" }, { weight: 1 }],
  },
  {
    featureType: "administrative.province",
    elementType: "geometry.stroke",
    stylers: [{ color: "#cbd5e1" }, { weight: 0.75 }],
  },
  {
    featureType: "administrative.locality",
    elementType: "labels.text.fill",
    stylers: [{ color: "#213a63" }],
  },
  {
    featureType: "landscape.natural",
    elementType: "geometry",
    stylers: [{ color: "#eef2f7" }],
  },
  {
    featureType: "poi",
    stylers: [{ visibility: "off" }],
  },
  {
    featureType: "road",
    elementType: "geometry",
    stylers: [{ color: "#ffffff" }],
  },
  {
    featureType: "road",
    elementType: "geometry.stroke",
    stylers: [{ color: "#dbe3ee" }],
  },
  {
    featureType: "road.highway",
    elementType: "geometry",
    stylers: [{ color: "#e2e8f0" }],
  },
  {
    featureType: "road.highway",
    elementType: "geometry.stroke",
    stylers: [{ color: "#cbd5e1" }],
  },
  {
    featureType: "road",
    elementType: "labels.text.fill",
    stylers: [{ color: "#64748b" }],
  },
  {
    featureType: "transit",
    stylers: [{ visibility: "off" }],
  },
  {
    featureType: "water",
    elementType: "geometry",
    stylers: [{ color: "#d7e8f7" }],
  },
  {
    featureType: "water",
    elementType: "labels.text.fill",
    stylers: [{ color: "#0369a1" }],
  },
];

let configured = false;
let mapsLibraryPromise: Promise<google.maps.MapsLibrary> | null = null;

export function loadGoogleMaps(locale: string): Promise<google.maps.MapsLibrary> {
  if (!API_KEY) {
    return Promise.reject(new Error("Missing NEXT_PUBLIC_GOOGLE_MAPS_API_KEY"));
  }
  if (!configured) {
    setOptions({
      key: API_KEY,
      v: "weekly",
      language: locale === "km" ? "km" : "en",
      region: "KH",
    });
    configured = true;
  }
  if (!mapsLibraryPromise) {
    mapsLibraryPromise = importLibrary("maps").catch((error) => {
      mapsLibraryPromise = null;
      throw error;
    });
  }
  return mapsLibraryPromise;
}

type GoogleMapsWindow = Window & { gm_authFailure?: () => void };

const authFailureListeners = new Set<() => void>();
let authFailureHookInstalled = false;

export function subscribeGoogleMapsAuthFailure(listener: () => void): () => void {
  authFailureListeners.add(listener);
  if (typeof window !== "undefined" && !authFailureHookInstalled) {
    const win = window as GoogleMapsWindow;
    const previous = win.gm_authFailure;
    win.gm_authFailure = () => {
      previous?.();
      authFailureListeners.forEach((cb) => cb());
    };
    authFailureHookInstalled = true;
  }
  return () => {
    authFailureListeners.delete(listener);
  };
}
