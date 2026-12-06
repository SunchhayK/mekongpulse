# Technologies to be used in the solution

| Layer | Stack |
| --- | --- |
| AI | Vertex AI Gemini 3.8 Flash for bulletin wording, the officer assistant, and the satellite second opinion. Gemini 3.8 Flash-Lite TTS for Khmer speech. Gemini audio understanding for Khmer voice questions. |
| Resilience | Ordered model fallback: 3.8, 3.7, 3.6, 3.5-lite. Google ADK agent, with a native tool-calling loop as backup. |
| Earth data | MRC telemetry, Open-Meteo, GloFAS v4, Google Flood Hub, Google Earth Engine (Sentinel-1 radar, Sentinel-2, Dynamic World). |
| Backend | Python 3.12, FastAPI, Pydantic, HTTPX, Shapely spatial index, Cloud Firestore Native (PostgreSQL in local dev and warm standby). |
| Frontend | Next.js 14 static export, React 18, Khmer-first routing, Google Maps, offline service worker for weak 3G. |
| Delivery | Google Cloud Run (`asia-southeast1`, Workload Identity), Cloud Storage, Cloud Tasks, OIDC Cloud Scheduler, Secret Manager, Firebase Hosting, Telegram Bot API webhook. |

**Why this stack.** The input data is free and public, and serverless Cloud Run scales to zero between patrol runs, so running cost is mostly Gemini. Gemini writes, speaks, listens, and checks satellite images. Fixed rules keep the risk verdict repeatable and auditable.

Visual: four columns: AI, data, backend, delivery.
