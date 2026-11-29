# MekongPulse improvements plan

Date: 2026-11-25
Scope: Ranked feature, reliability, forecasting, and infrastructure upgrades, mapped to Google Cloud products where applicable.

## Priority summary

| Rank | Priority | Initiative | Primary Google Cloud products |
| :--- | :--- | :--- | :--- |
| 1 | P0 (Critical) | Fix production data-layer parity and move to a single SQL + spatial store | Cloud SQL (PostgreSQL + PostGIS), Memorystore for Redis |
| 2 | P0 (Critical) | Replace in-process background tasks and serial Telegram fan-out with durable queues | Cloud Tasks, Pub/Sub |
| 3 | P0 (Critical) | Harden officer auth, public write endpoints, and scheduler auth | Firebase Authentication, Cloud Armor, Cloud Scheduler OIDC / IAM |
| 4 | P1 (High) | Expand river gauge coverage and layer real multi-day flood forecasts | Google Flood Hub API |
| 5 | P1 (High) | Move sensor QC ahead of risk classification and fix debounce logic | Cloud Monitoring |
| 6 | P1 (High) | Migrate AI runtime to IAM-authenticated Vertex AI with unified model rotation | Vertex AI (Gemini Flash, TTS, Audio) |
| 7 | P2 (Medium) | Build a verification and calibration loop from field reports and satellite water extent | BigQuery, BigQuery ML, Google Earth Engine |
| 8 | P2 (Medium) | Wire full distributed tracing and operational alerting | Cloud Trace, Cloud Logging, Cloud Monitoring |
| 9 | P3 (Low) | Accelerate rural voice delivery and add offline-first commune caching | Cloud Storage, Cloud CDN, Firebase Hosting (PWA) |
| 10 | P3 (Low) | Expand agronomy profiles beyond single-stage rice and add multi-channel delivery | Cloud Run Jobs, Cloud Translation (optional fallback) |

---

## P0: Production stability and security

### 1. Unify persistence and externalize shared runtime state
- **Problem:** Maintaining both `PostgresRepository` and `FirestoreRepository` has caused production-only regressions (missing `lat`/`lng` on the basin map, string vs. integer `patrol_run_id` crashes, missing composite indexes, inverted sync age). Meanwhile, `PasscodeRateLimiter`, `ModelRotator` cooldowns, `_weather_cache`, and `_polish_cache` live in process memory, which breaks once Cloud Run scales beyond 1 instance.
- **Improvement:** Standardize production on PostgreSQL with PostGIS so development, staging, and production run the exact same `asyncpg` repository, atomic `UPDATE ... WHERE status = 'pending_approval'` watch locks, and spatial queries. Move rate limiting, model cooldowns, and weather/polish caches into Redis. (If keeping Firestore to stay serverless, add a committed `firestore.indexes.json`, fix the 4 adapter bugs, and still add Redis for shared state.)
- **Google Cloud products:** **Cloud SQL for PostgreSQL** (with PostGIS extension, connected via Cloud SQL Auth Proxy on Cloud Run) + **Memorystore for Redis**.

### 2. Decouple async work from HTTP request lifecycles
- **Problem:** `POST /api/v1/patrol/run` currently runs `_auto_watch` inside FastAPI `BackgroundTasks` (which Cloud Run throttles after returning HTTP 200) and sends Telegram alerts in a sequential `for sub in subscribers:` loop inside `dispatcher.py` that will exceed the 280 s Cloud Scheduler timeout as subscriber counts grow.
- **Improvement:** Have `/patrol/run` finish sync + risk transition detection quickly, then enqueue one task per watch-officer run and batched tasks for Telegram voice-note fan-out with automatic retries, backoff, and deduplication keys (preventing duplicate posts).
- **Google Cloud products:** **Cloud Tasks** (rate-limited HTTP queues targeting Cloud Run endpoints for Telegram's 30 msg/sec cap and per-commune watch runs) or **Pub/Sub** push subscriptions.

### 3. Per-officer authentication, WAF rate limiting, and OIDC scheduling
- **Problem:** Officers share a single `OFFICER_PASSCODE`, so `agent_runs.approved_by` only records `"officer"` rather than a real person. `/api/v1/subscriptions` and `POST /api/v1/communes/{code}/reports` are unauthenticated, and Cloud Scheduler sends a static `ADMIN_TOKEN` bearer secret.
- **Improvement:**
  - Replace the shared passcode with per-officer accounts and verify ID tokens in FastAPI so every watch approval, rejection, and channel publish has an auditable identity.
  - Lock `/api/v1/subscriptions` to admin/bot callers and rate-limit public endpoints (`/reports`, `/advisor`, `/advisor/transcribe`) at the edge.
  - Authenticate Cloud Scheduler jobs using short-lived OIDC tokens validated by Cloud Run IAM instead of static bearer tokens.
- **Google Cloud products:** **Firebase Authentication** (already on project `ai-builder-cup-9f8cd`), **Cloud Armor** (in front of a Serverless NEG + External Application Load Balancer for Cloud Run), and **Cloud Scheduler OIDC** + **IAM**.

---

## P1: Forecasting accuracy and operational reliability

### 4. Expand MRC gauge roster and integrate multi-day flood forecasting
- **Problem:** `stations.json` monitors only 4 gauges (Kompong Cham, Prek Kdam, Chaktomuk, Koh Khel). Communes in Stung Treng, Kratie, Prey Veng, Battambang, and Siem Reap sit 150-300 km from their assigned gauge, where the 50 km DEM proxy rule is disabled and local inundation cannot be detected. Current lead time is also a linear 3-hour rate extrapolation that cannot predict upstream crest arrival 2-5 days ahead.
- **Improvement:**
  - Add the remaining live MRC Cambodian gauges (Stung Treng, Kratie, Neak Luong, Phnom Penh Port, Kampong Luong) and re-run nearest-station assignment in `commune_gazetteer_2025.json`.
  - Layer multi-day river discharge and inundation extent forecasts alongside live MRC readings so communes receive 3-7 day early warnings before local water even starts rising.
- **Google Cloud products:** **Google Flood Hub API** (5-7 day AI hydrological forecasts and inundation polygons for the Mekong basin).

### 5. Move sensor QC ahead of risk classification and refine alert rules
- **Problem:** Spike, stuck-gauge, and out-of-range checks run only in `evidence.py` when an officer inspects a commune, not during `Pipeline.poll_station()`. A single corrupt gauge tick can trigger false `WARNING` alerts, while the 6-hour debounce can block a genuine `WARNING` -> `DANGER` escalation.
- **Improvement:**
  - Run range and spike validation inside `poll_station()`; treat rejected ticks as unavailable so the pipeline falls back to the adjacent station with its empirical hydraulic offset.
  - Smooth `rate_of_rise_m_per_hr` over a rolling window (or require two consecutive elevated 15-minute readings) before triggering `RIVER_PULSE`.
  - Allow severity upgrades (`WARNING` -> `DANGER`) to bypass the 6-hour debounce.
  - Persist `rain_mm` from MRC so `HydrographChart` displays observed gauge rainfall alongside water levels.
- **Google Cloud products:** **Cloud Monitoring** custom metrics and alert policies on `TELEMETRY_WARNING` spikes and gauge failover frequency.

### 6. Standardize AI calls on Vertex AI with unified model rotation
- **Problem:** Free-tier Gemini API keys hit daily per-model quotas, `bulletin.py` skips `ModelRotator`, and self-hosted Vertex AI relies on a mounted service-account JSON file (`vertex-sa.json`).
- **Improvement:**
  - Route all four AI surfaces (advisor, bulletin polish, TTS, STT) through `ModelRotator` and Vertex AI on Cloud Run using native Workload Identity / service-account IAM with zero static keys.
  - Pre-synthesize Khmer audio asynchronously for communes entering `WARNING`/`DANGER` during patrol so the first farmer or chief opening `/commune` gets instant playback instead of waiting 20-40 seconds.
- **Google Cloud products:** **Vertex AI** (Gemini Flash text/tool calling, Gemini TTS, Gemini audio transcription) + **Secret Manager** (only for Telegram tokens).

---

## P2: Verification, analytics, and observability

### 7. Ground-truth verification and threshold calibration loop
- **Problem:** `field_reports` (`water_reached` / `no_water`) are displayed in a list on `/commune` but never analyzed against past risk predictions or used to improve warning accuracy.
- **Improvement:**
  - Stream `hydro_observations`, `weather_forecasts`, `sentinel_alerts`, and `field_reports` into an analytical warehouse to track precision, recall, and lead-time error per commune and per station.
  - Cross-check field reports and `DANGER` alerts against satellite radar water-extent masks during monsoon events to validate which lowland communes flood before gauge alarm stage.
  - Use historical paired data to calibrate per-commune `LEVEE_MARGIN_M` and flood-arrival lead times instead of a single 0.30 m basin-wide constant.
- **Google Cloud products:** **BigQuery** (warehouse + scheduled queries), **BigQuery ML** (per-commune threshold calibration and arrival-time regression), and **Google Earth Engine** (Sentinel-1 SAR flood-extent verification).

### 8. End-to-end tracing and SLO alerting
- **Problem:** `app.py` parses and emits W3C `traceparent` headers and structured JSON logs, but no spans are exported to a tracing backend, and there are no automated alerts when MRC polling fails, watch runs error, or latency budgets are breached.
- **Improvement:**
  - Instrument FastAPI, `httpx`, `asyncpg`, and Gemini/Vertex clients with OpenTelemetry and export spans directly to GCP.
  - Create log-based metrics and alerting policies for `MRC_STATION_TIMEOUT`, `WATCH_PUBLISH_FAILED`, `TTS_UNAVAILABLE`, and p95 latency SLO breaches.
- **Google Cloud products:** **Cloud Trace**, **Cloud Logging** (log-based metrics), and **Cloud Monitoring** (dashboards + Slack/Telegram/email alert channels).

---

## P3: Rural UX and product expansion

### 9. Faster voice playback and offline-resilient commune bulletins
- **Problem:** Farmers and commune chiefs in rural Cambodia frequently open shared `/commune` links on congested 3G/4G connections. Currently audio is served directly from origin (Cloudflare Tunnel or uncached GCS), and the web app fails completely when offline.
- **Improvement:**
  - Serve cached MP3 bulletins through an edge CDN with immutable cache headers (already supported by content-addressed filenames).
  - Add a lightweight service worker (PWA) to the Firebase-hosted `/commune` page so the last viewed commune briefing and its Khmer MP3 play offline when forwarded in the field.
- **Google Cloud products:** **Cloud Storage** + **Cloud CDN**, and **Firebase Hosting**.

### 10. Richer agronomic profiles and automated seasonal reminders
- **Problem:** Agronomy rules only cover four static rice stages and assume farmers remember to update their crop stage in Telegram as the season progresses.
- **Improvement:**
  - Store an optional planting date on each subscription so the system automatically advances `TILLERING` -> `VEGETATIVE` -> `FLOWERING` -> `RIPENING` over the 90-120 day rice cycle (with one-tap confirmation prompts in Telegram).
  - Add short-cycle vegetable and livestock directives for riverbank communes, and fix `deploy_gcp.sh` to schedule the daily 07:00 `Asia/Phnom_Penh` bilingual digest automatically.
- **Google Cloud products:** **Cloud Scheduler** (daily digest + weekly stage-advance job) + **Cloud Run Jobs**.
