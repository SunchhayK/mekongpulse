# Technologies to be used in the solution

| Layer | Stack |
| --- | --- |
| AI | Gemini 3.8 Flash for bulletin wording, the officer assistant and the satellite second opinion. Gemini 3.8 Flash-Lite TTS for Khmer speech. Gemini audio understanding for Khmer voice questions. |
| Resilience | Ordered model fallback: 3.8, 3.7, 3.6, 3.5-lite. Google ADK agent, with a native tool-calling loop as backup. |
| Earth data | MRC telemetry, Open-Meteo, GloFAS v4, Google Flood Hub, Google Earth Engine (Sentinel-1 radar, Sentinel-2, Dynamic World). |
| Backend | Python 3.12, FastAPI, Pydantic, HTTPX, Shapely spatial index, PostgreSQL. |
| Frontend | Next.js 14 static export, React 18, Khmer-first routing, Google Maps, offline service worker for weak 3G. |
| Delivery | Telegram Bot API, Firebase Hosting, Docker Compose behind a Cloudflare tunnel. |

**Why this stack.** The input data is free and public, so running cost is mostly Gemini. Gemini writes, speaks, listens and checks satellite images. Fixed rules keep the risk verdict repeatable and auditable.

Visual: four columns: AI, data, backend, delivery.
