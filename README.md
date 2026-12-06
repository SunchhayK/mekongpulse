# MekongPulse (មេគង្គភលស៍)

> Autonomous, commune-level flood early warning and crop-specific agricultural advisory system for Cambodia across the Mekong, Bassac, Tonle Sap, Sekong, and western tributary basins (monorepo v0.24.0).
>
> **Winner, Most Impactful Solution** at the **Google Cloud AI Builder Cup 2026 Grand Finale** (Singapore, 4 Dec 2026, Team ByteLab, Cambodia, selected from the top 50 finalists).

---

## Architecture overview

```
                      ┌──────────────────────────────────────────────────┐
                      │   Upstream Hydrological, Weather & EO Sources    │
                      │ • MRC Telemetry (11 Cambodian Gauges)            │
                      │ • Open-Meteo (10d Rain, Soil, Multi-Model Ens.)  │
                      │ • GloFAS v4 & Google Flood Hub (7–14d Forecasts) │
                      │ • Google Earth Engine (Sentinel-1/2, Dyn. World) │
                      └────────────────────────┬─────────────────────────┘
                                               │
                                               ▼
                      ┌──────────────────────────────────────────────────┐
                      │        projects/shared (Domain Engine)           │
                      │ • 15-min Ingestion, Sensor QC & Gauge Failover   │
                      │ • Spatial Risk Reasoner (1,661/1,661 Communes)   │
                      │ • 6-Factor Data-Driven Confidence (0–100)        │
                      │ • Multi-Crop Agronomy (Rice, Vegetables, Stock)  │
                      │ • Pure-Khmer Cached TTS (v5) & Gemini STT        │
                      │ • Sentinel Patrol, Daily Digest & Watch Runs     │
                      │ • Earth Engine Satellite Clip & BigQuery Export  │
                      └───────────────┬──────────────────┬───────────────┘
                                      │                  │
                      ┌───────────────┘                  └───────────────┐
                      ▼                                                  ▼
┌─────────────────────────────────────────────┐    ┌───────────────────────────────────────────┐
│        projects/backend (FastAPI)           │    │          projects/bot (Telegram)          │
│ • REST API, Evidence, Field Reports, GEE    │    │ • Bilingual Khmer/English Onboarding      │
│ • Officer Auth (Passcode HMAC / Firebase)   │    │ • GPS Pin, Fuzzy Search, Multi-Crop Sub   │
│ • Officer Assistant, Watch Inbox & Rate Lim │    │ • HTML Broadcasts, Voice Notes & /report  │
│ • PostgreSQL (dev/stg) / Firestore (prod)   │    │ • One-Tap /watch Picker & Officer Approve │
│ • Redis StateStore, Cloud Tasks, OTel Trace │    │ • Polling (dev/stg) & Webhook (prod)      │
└──────────────────────┬──────────────────────┘    └───────────────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────┐
│       projects/frontend (Next.js 14 PWA)    │
│ • Google Maps Basin Risk Map & Clustering   │
│ • 7–14d Hydrographs w/ P25–P75 & Rain Bars  │
│ • Commune Satellite Flood Inspector (GEE)   │
│ • Khmer Voice Player, Evidence & CSV Export │
│ • Officer Assistant + Watch Approval Inbox  │
│ • Rural 3G Service Worker & Offline Banner  │
└─────────────────────────────────────────────┘
```

---

## Evidence at a glance

**2026 wet-season backtest** (`2026-06-01` to `2026-10-31`, `n = 1,157` communes, `369` Sentinel-1 SAR-flooded, `max_lead_days = 14`, merged `1.5 m` elevation gate, river-stage + elevation rules):

| Min tier | Hits / Flooded | Hit rate | Warned | False alarms | FAR | FA rate | Median lead |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ADVISORY+ | 271 / 369 | 73.4% | 928 | 584 | 62.9% | 74.1% | 12.0 days |
| WARNING+ | 45 / 369 | 12.2% | 159 | 58 | 36.5% | 7.4% | 10.0 days |
| **DANGER+** | **45 / 369** | **12.2%** | **100** | **6** | **6.0%** | **0.8%** | **10.0 days** |

- **Honest recall & timing:** River-only recall is `12.2%` at `WARNING+` and `DANGER+`. Of the 100 communes escalated to `DANGER`, 94 flooded on Sentinel-1, of which 45 were warned inside the 14-day window (the rest were flagged after SAR already showed water). Replaying Open-Meteo Historical Archive rain + soil moisture with zero changes to `risk.py` nudges `WARNING+` recall to `13.3%` (`53.0%` FAR) and `ADVISORY+` to `77.2%` (all 1,157 communes warned), leaving `DANGER+` unchanged at `12.2%` / `6.0%` FAR.
- **Real Vertex Gemini advisor eval (2 Dec 2026, `59fb15e`, `n = 28` questions, 13 in Khmer):** 100.0% tool call before risk claims, 100.0% required tool called, 100.0% publish guard, **100.0% numeric fidelity** (23/23), **93.3% English purity** (14/15), **84.6% Khmer purity** (11/13, up from 30.8%), **78.6% all-checks pass** (22/28, up from 46.4%), and 20.0% (1/5) on the frozen strict refusal substring list (transcript audit confirms 5/5 out-of-scope prompts declined with 0 tool calls; see [`docs/evidence/llm-evals.md`](docs/evidence/llm-evals.md)).
- **Full evidence artifacts:** [`docs/evidence/facts.md`](docs/evidence/facts.md) · [`docs/evidence/backtest.md`](docs/evidence/backtest.md) · [`docs/evidence/llm-evals.md`](docs/evidence/llm-evals.md) · [`docs/evidence/figures/`](docs/evidence/figures/) · [`docs/evidence/notebooks/mekongpulse_2026_evaluation.ipynb`](docs/evidence/notebooks/mekongpulse_2026_evaluation.ipynb)

## How we use Google Cloud

- **Cloud Run (`asia-southeast1`, Singapore):** Live production FastAPI backend & Telegram webhook (`https://mekongpulse-backend-bjaa3dcqpa-as.a.run.app`, `1 GiB` / `2 vCPU`, `min-instances=0`, request-based `--cpu-throttling`, native **Workload Identity** with zero service-account key files).
- **Cloud Firestore Native & Cloud Storage:** Live document persistence in `asia-southeast1` (4 composite indexes + 30 s write-invalidated `risk_map` cache in [`firestore_repo.py`](projects/shared/src/mekong_shared/firestore_repo.py)) and public CORS-enabled GCS Khmer MP3 bucket (`gs://mekongpulse-audio-385039572446`).
- **Cloud Scheduler (OIDC), Cloud Tasks & Secret Manager:** Three OIDC-authenticated scheduled jobs (15-min patrol, 07:00 ICT daily digest, weekly stage-advance), durable watch/fan-out queues, and 6 managed runtime secrets.
- **Vertex AI Gemini (`global`):** Text reasoning (`gemini-3.8-flash` with fallback chain), ADK / native ReAct agent tool-calling with runtime grounding guard, verbatim pure-Khmer TTS (`gemini-3.8-flash-lite-tts`), Khmer/English STT, and the multimodal Sentinel-1 radar second opinion.
- **Firebase Hosting, Google Maps & Google Earth Engine:** Live static Next.js 14 PWA (`ai-builder-cup-9f8cd.web.app`), Google Maps basin view, and on-demand Earth Engine Sentinel-1/2 + Dynamic World flood inspection.

---

## Key features

- **11-gauge telemetry with failover and QC.** Polls 11 live Cambodian MRC river gauges every 15 minutes with pre-classification range/spike QC, adjacent-station failover using 7-day refreshed 30-day empirical hydraulic offsets, and a 72-hour cached fallback cap.
- **7–14 day multi-source flood forecasts and confidence scoring.** Combines Open-Meteo 10-day precipitation, deep soil moisture, and WeatherNext 3 / ECMWF IFS / GFS ensembles with fused GloFAS v4 and Google Flood Hub forecasts. Scores all 1,661 MEF communes across four risk tiers with coastal/80 km watershed gating and a deterministic 0–100 6-factor confidence breakdown.
- **Multi-crop, stage-aware directives.** Produces deterministic Khmer and English field actions for rice (`TILLERING`, `VEGETATIVE`, `FLOWERING`, `RIPENING`, or derived from a planting date with weekly stage-advance reminders), vegetables, and livestock, including 3–14 day flood prep and `ADVISORY` watch actions.
- **Pure-Khmer spoken bulletins and structured broadcasts.** Generates content-addressed Khmer MP3 voice notes (`AUDIO_CACHE_VERSION = v6`, verbatim pure-Khmer with zero spoken prompt prefix) via Gemini TTS (`gemini-3.8-flash-lite-tts` + `lameenc`) stored on Cloud Storage, paired with structured Markdown transcripts and safe Telegram HTML broadcasts linking straight to each commune page.
- **Autonomous sentinel patrol and daily digests.** Runs single-flight locked patrols on a 15-minute schedule, groups alerts by `(crop_type, crop_stage)`, enforces 6-hour per-commune debouncing while letting strict escalations (`WARNING` to `DANGER`) break through, prunes dead Telegram chats, and sends a 07:00 ICT bilingual daily digest.
- **Google Maps GIS console and Earth Engine satellite inspector.** Provides a bilingual (`km`/`en`) Next.js PWA with a clustered Google Maps basin view, tappable commune markers, 7–14 day hydrographs with P25–P75 bands and rainfall bars, paginated risk lists with formula-safe CSV export, and a per-commune Google Earth Engine view (Sentinel-1 SAR flood extent, Dynamic World 10m water probability, and Sentinel-2 optical imagery).
- **Rural 3G PWA offline resilience.** Caches app shells, API reads, and spoken Khmer MP3s via `public/sw.js` (`v3`), drops CORS preflight headers on `GET` requests, applies `AbortController` timeouts, switches to a light basemap under `Save-Data`, and falls back to local cached commune search with an offline status banner.
- **Gemini radar second opinion.** Gemini compares the dry-season and latest Sentinel-1 radar thumbnails for a commune with the Earth Engine flood numbers and the official risk tier, and returns strict JSON (`consistent`, `more_water_than_predicted`, `less_water_than_predicted`, or `inconclusive`) with a Khmer/English summary, confidence, and caveats. It never changes the risk tier. It is exposed as `GET /api/v1/communes/{code}/satellite/opinion`, as the officer agent's `inspect_satellite` tool, and as a card on the commune satellite view; `more_water_than_predicted` queues a watch run for officer review.
- **Officer assistant and human-in-the-loop watch inbox.** Offers a tool-calling Gemini/ADK officer assistant with Khmer/English voice input (Gemini STT) and a watch inbox that queues deterministic bilingual drafts plus agent tool traces for officer approval (via HMAC passcode session or Firebase Auth role/email allowlist) before posting to Telegram.
- **Verification and threshold calibration.** Includes ground-truth field reports (Telegram `/report` and web), BigQuery telemetry/alert exports, SQL/API threshold calibration (`/api/v1/analytics/*`), and a Sentinel-1 SAR CLI verifier (`projects/analytics/gee_sar_verify.py`).

---

## Evidence and evaluation

- Facts table (every headline number and its source): [`docs/evidence/facts.md`](docs/evidence/facts.md)
- Backtest harness, real MRC replays and the ground-truth gap: [`docs/evidence/backtest.md`](docs/evidence/backtest.md)
- Advisor eval set (28 Khmer/English questions) and how to run it against Gemini: [`docs/evidence/llm-evals.md`](docs/evidence/llm-evals.md)
- Finale pitch kit: [`projects/pitch/`](projects/pitch/)

---

## Multi-Environment Configuration

MekongPulse supports three operating environments out-of-the-box. All scripts, environment presets, and container definitions live under `projects/`, and the commands below run from the repository root:

| Environment       | Database                                 | Storage          | Bot Mode | Network / Port                             | Primary Use Case                          |
| :---------------- | :--------------------------------------- | :--------------- | :------- | :----------------------------------------- | :---------------------------------------- |
| **`development`** | Local PostgreSQL (`pg_db:5432`)          | Local            | Polling  | Localhost (`:8080`, `:3000`)               | Rapid local code changes with auto-reload |
| **`staging`**     | Host PostgreSQL (`host.docker.internal`) | Local / GCS      | Polling  | Docker Network                             | Containerized multi-service integration   |
| **`production`**  | Cloud Firestore Native                   | GCS Audio Bucket | Webhook  | Cloud Run API (`:8080`) + Firebase Hosting | Scalable serverless cloud deployment      |

### Switching Environments with 1 Command

Use [`projects/scripts/switch_env.sh`](projects/scripts/switch_env.sh) to switch the active environment preset:

```bash
# Switch to Development
./projects/scripts/switch_env.sh development

# Switch to Staging
./projects/scripts/switch_env.sh staging

# Switch to Production
./projects/scripts/switch_env.sh production
```

The script points `projects/.env` at the chosen preset (a symlink — all services and Docker Compose read it) and prints the active environment. The presets live only on your machine (`.env.*` is gitignored — they carry real secrets).

---

## Running the Application

### 1. Development Mode (All Services Concurrently)

Start the entire system with a single command:

```bash
./projects/scripts/run_dev.sh
```

This launches:

- **FastAPI Backend** on [`http://localhost:8080`](http://localhost:8080)
- **Next.js Web GIS Dashboard** on [`http://localhost:3000`](http://localhost:3000)

Press `Ctrl+C` at any time to gracefully terminate all processes.

Pass `--bot` to also start the **Telegram Bot** in live polling mode:

```bash
./projects/scripts/run_dev.sh --bot
```

### 2. Containerized Staging Mode (Docker Compose)

Run the containerized microservices stack locally:

```bash
./projects/scripts/switch_env.sh staging
docker compose -f projects/docker-compose.yml up --build
```

> **Note**: Uses the existing local PostgreSQL container (`pg_db` on port 5432) via `host.docker.internal:5432`. No duplicate PostgreSQL container is created.

### 3. Production Deployment (Live on Google Cloud + Firebase)

> **Live production (`asia-southeast1`, Singapore):** The backend API and Telegram webhook (`@mekongpulse_bot`) run live on **Google Cloud Run** (`https://mekongpulse-backend-bjaa3dcqpa-as.a.run.app`, project `ai-builder-cup-mekong-pulse`, `1 GiB` / `2 vCPU`, `min-instances=0`, `--cpu-throttling`, native Workload Identity) backed by **Cloud Firestore Native**, **Cloud Storage**, **Secret Manager**, **Cloud Tasks**, and **Cloud Scheduler (OIDC)**. The static Next.js 14 PWA runs on **Firebase Hosting** (`https://ai-builder-cup-9f8cd.web.app`). See section 5 for the warm self-hosted standby (`labyrinth.ts`).

The backend, scheduler jobs, and secrets deploy to Google Cloud; the dashboard deploys to Firebase Hosting. Both scripts are dry-run by default — they print every command for review before anything executes:

```bash
./projects/scripts/deploy_gcp.sh             # review the plan (backend + infra, then web)
DRY_RUN=0 ./projects/scripts/deploy_gcp.sh   # execute (requires gcloud auth + real secrets in .env.production)

# Dashboard-only redeploy (e.g. after the backend URL changes)
./projects/scripts/deploy_web_firebase.sh https://<backend-url>
DRY_RUN=0 ./projects/scripts/deploy_web_firebase.sh   # requires: bunx firebase-tools login
```

The dashboard is built as a static export (`NEXT_OUTPUT=export`) with the backend URL baked in, and served from `ai-builder-cup-9f8cd.web.app` (`FIREBASE_PROJECT` in `.env.production`).

### 4. Free-Tier Live Demo (no Google Cloud billing)

The full GCP stack (Cloud Run, Firestore, Cloud Scheduler) requires a billing account on the project. Without one, the dashboard still goes public on Firebase Hosting (free tier) with the API served from this machine through a free Cloudflare tunnel:

```bash
# 1. Start the free tunnel FIRST (no account needed; the URL changes every run).
#    HTTP/2 is more reliable than the default QUIC on flaky networks.
cloudflared tunnel --url http://localhost:8080 --protocol http2
#    note the https://<name>.trycloudflare.com URL it prints

# 2. In another terminal: the API, told its public URL so audio links point at the tunnel
cd projects && set -a && source .env.development && set +a
export PUBLIC_BASE_URL=https://<name>.trycloudflare.com
cd backend && uv run uvicorn mekong_backend.main:app --port 8080

# 3. Publish the dashboard against that URL
cd projects && DRY_RUN=0 ./scripts/deploy_web_firebase.sh https://<name>.trycloudflare.com

# 4. Optional: the Telegram bot (polling — keep a single bot process per token)
cd projects && set -a && source .env.development && set +a
cd bot && uv run python -m mekong_bot.main
```

Caveats: the API is reachable only while this machine is awake and the tunnel is running; the tunnel URL changes per session, so after a tunnel restart re-run steps 2–3 (the API must learn the new `PUBLIC_BASE_URL` and the dashboard must be republished against it). For a stable URL without GCP billing, prefer the self-hosted API below.

### 5. Warm Standby / Self-Hosted API (`labyrinth.ts`)

Before migrating to Cloud Run, the API ran on the `labyrinth.ts` host (`labyrinth`) as a Docker Compose stack (`db`, `backend`, `bot`) with PostgreSQL behind a Cloudflare tunnel (`https://mekongpulse-api.labyrinth.buzz`). `db` and `backend` remain running as a warm rollback standby (the polling `bot` container is stopped while Cloud Run serves the Telegram webhook).

```bash
# Deploy updates on the server (~/mekongpulse)
ssh labyrinth
cd ~/mekongpulse && git pull
cd ~/mekongpulse/projects
docker compose -f docker-compose.server.yml -f docker-compose.vertex.yml --profile bot up -d --build
```

One-time ingress, secrets, and schedule (already configured on `labyrinth`):

- Cloudflare Zero Trust → Networks → Tunnels → public hostname `mekongpulse-api.labyrinth.buzz` → `http://127.0.0.1:8080`.
- Server-only `.env.staging` (in `~/mekongpulse/projects/`) and `~/mekongpulse/secrets/vertex-sa.json` (mounted read-only via `docker-compose.vertex.yml`).
- Cron every 15 minutes mirrors the Cloud Scheduler jobs: `/home/ruined/mekongpulse/projects/scripts/server_sync.sh` (patrol run, which executes telemetry sync first, logging to `~/mekongpulse/cron.log`).
- Daily 07:00 Asia/Phnom_Penh cron posts the bilingual digest: `scripts/server_digest.sh`.
- Officers sign in on the assistant page via `POST /api/v1/officer/login` with `OFFICER_PASSCODE` (falling back to `ADMIN_TOKEN` when unset) or Firebase Auth (`officer`/`admin` claims or `OFFICER_ALLOWED_EMAILS`) to receive a signed session token for watch approvals and channel publishing. `WEB_BASE_URL` (defaulting to the Firebase site) sets the commune links in channel posts and drafts (`{WEB_BASE_URL}/km/commune?code=...`), and `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` enables the Google Maps basin and satellite views at frontend build time.

```bash
# Publish the dashboard to Firebase Hosting against the hosted API
cd projects && DRY_RUN=0 ./scripts/deploy_web_firebase.sh https://mekongpulse-api.labyrinth.buzz

# Precompute the Gemini radar second opinion for a demo commune (Batheay, 030101).
# Cached per commune + radar pass + tier; "inconclusive" lists the reason in caveats.
curl -fsS https://mekongpulse-api.labyrinth.buzz/api/v1/communes/030101/satellite/opinion | python3 -m json.tool
```

Caveats: the stack runs with `ENVIRONMENT=staging` (PostgreSQL + local audio; no GCS needed), `restart: unless-stopped` keeps it up across server reboots, and the Telegram bot runs as a single polling instance under `--profile bot` (keep only one process per bot token). Optional cloud add-ons (`REDIS_URL`, Cloud Tasks queues, Google Earth Engine service account, and BigQuery calibration exports) degrade gracefully when unconfigured.

---

## Testing across projects

Run automated test suites and frontend build verification across all packages (**894 tests total**, verified 3 Dec 2026):

```bash
# 1. Shared Domain Engine (504 tests, incl. CAP 1.2, SHA-256 audit, scenarios, backtest, and advisor eval)
cd projects/shared && uv run pytest

# 2. Telegram Bot Service (95 tests)
cd projects/bot && uv run pytest

# 3. FastAPI Backend (182 tests)
cd projects/backend && uv run pytest

# 4. Frontend unit tests (113 tests), typecheck, and standalone + static export builds
cd projects/frontend && bun test && bun run typecheck && bun run build && NEXT_OUTPUT=export bun run build
```
