# MekongPulse Infrastructure & Google Cloud Architecture

This document catalogs the complete infrastructure behind **MekongPulse** across all three layers:

1. **Google Cloud & Google products** (actively used today vs. implemented for future full-GCP migration),
2. **Self-hosted production stack** (`labyrinth.ts` + Cloudflare Tunnel), and
3. **Local development, staging, and external data feeds**.

---

## 1. End-to-End Architecture

```mermaid
flowchart TB
    subgraph Clients["Users & Clients"]
        Farmer["Farmers & Commune Chiefs\n(Telegram Mobile / Voice)"]
        Officer["Provincial Officers\n(Web PWA on 3G / Desktop)"]
    end

    subgraph GoogleActive["Google Cloud & Google Products (Active)"]
        FBHost["Firebase Hosting\nai-builder-cup-9f8cd.web.app\n(Static Next.js 14 PWA)"]
        FBAuth["Firebase Auth\n(Optional Officer Sign-In)"]
        GMaps["Google Maps JS API\n(Basin Map & Clustering)"]
        Vertex["Vertex AI / Gemini API\n• gemini-3.8-flash (+ fallbacks)\n• gemini-3.8-flash-lite-tts (Khmer TTS)\n• Gemini STT & Radar Second Opinion\n• ADK / ReAct Officer Agent"]
        GEE["Google Earth Engine\n• Sentinel-1 SAR Flood Extent\n• Dynamic World 10m Water\n• Sentinel-2 Optical"]
        FloodHub["Google Flood Hub API\nfloodforecasting.googleapis.com"]
    end

    subgraph Ingress["Public Ingress"]
        CF["Cloudflare Zero Trust Tunnel\nmekongpulse-api.labyrinth.buzz\n→ 127.0.0.1:8080"]
    end

    subgraph Labyrinth["Self-Hosted Server (labyrinth.ts — Docker Compose)"]
        Backend["FastAPI Backend\nmekong-backend (:8080)\nREST API + /audio StaticFiles"]
        Bot["Telegram Bot Poller\nmekong-bot (--profile bot)"]
        PG["PostgreSQL 16 Alpine\n(pgdata volume)"]
        AudioVol["Local Audio Cache\n./data/audio (MP3 v5)"]
        Cron["Host Cron\n• */15m server_sync.sh\n• 07:00 ICT server_digest.sh"]
    end

    subgraph External["External Non-Google Feeds"]
        MRC["MRC Telemetry API\n11 Cambodian River Gauges"]
        OM["Open-Meteo APIs\nWeather, Ensembles & GloFAS v4"]
        TG["Telegram Bot API"]
    end

    Officer --> FBHost
    Officer --> GMaps
    Officer --> FBAuth
    FBHost -->|"HTTPS REST + CORS"| CF
    CF --> Backend
    Farmer <--> TG
    TG <-->|"Long Polling"| Bot
    Bot --> PG
    Bot --> AudioVol
    Bot --> Vertex
    Backend --> PG
    Backend --> AudioVol
    Backend --> Vertex
    Backend --> GEE
    Backend --> FloodHub
    Backend --> MRC
    Backend --> OM
    Cron -->|"POST /api/v1/patrol/run\nPOST /api/v1/digest/send"| Backend
```

---

## 2. Google Cloud & Google Products Inventory

### 2.1 Actively Used in Current Production / Workflows

| Google Product / API                              | Service ID / Endpoint                                   | Where Used in Codebase                                                                                                                                                                                                         | Auth / Config                                                                                                                                                       | Billing Profile                                                                                                                                       |
| :------------------------------------------------ | :------------------------------------------------------ | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------ | :---------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Vertex AI (Gemini Text, Multimodal, STT, TTS)** | `aiplatform.googleapis.com` (`asia-southeast1` default) | `projects/shared/src/mekong_shared/adk_agent.py`, `tts.py`, `satellite_opinion.py`, `config.py`, `projects/docker-compose.vertex.yml`                                                                                          | Service account mounted read-only on `labyrinth` at `/secrets/vertex-sa.json` (`GOOGLE_APPLICATION_CREDENTIALS`, `USE_VERTEX_AI=true`), or `GEMINI_API_KEY` locally | **Pay-per-token** (text input/output, Sentinel-1 image input, and audio output tokens for `gemini-3.8-flash-lite-tts` / `gemini-3.7-flash-tts`)       |
| **Google Earth Engine**                           | `earthengine.googleapis.com`                            | On-demand commune satellite inspector (`projects/shared/src/mekong_shared/earth_engine.py`), SAR verifier (`projects/analytics/gee_sar_verify.py`), 2026 backtest truth builder (`projects/scripts/build_sar_ground_truth.py`) | `EARTH_ENGINE_PROJECT=ai-builder-cup-9f8cd` + optional `EARTH_ENGINE_SERVICE_ACCOUNT_FILE` (or `vertex-sa.json`)                                                    | Free on non-commercial EE projects; **billed per EECU-hour** if attached to a commercial billing account                                              |
| **Firebase Hosting**                              | `firebasehosting.googleapis.com`                        | Hosts the static Next.js 14 PWA (`NEXT_OUTPUT=export`) at `https://ai-builder-cup-9f8cd.web.app` via `projects/scripts/deploy_web_firebase.sh`                                                                                 | `FIREBASE_PROJECT=ai-builder-cup-9f8cd` (`firebase-tools`)                                                                                                          | Free Spark tier (10 GB storage, 360 MB/day transfer)                                                                                                  |
| **Google Maps JavaScript API**                    | Maps JS SDK                                             | Basin risk map & commune satellite overlay (`projects/frontend/src/components/BasinMap.tsx`)                                                                                                                                   | Build-time `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY`                                                                                                                        | Requires billing enabled on the Maps GCP project (`ai-builder-cup-9f8cd` currently has Maps billing disabled → `BillingNotEnabledMapError` watermark) |
| **Google Flood Hub API**                          | `https://floodforecasting.googleapis.com/v1`            | 7–14 day flood forecast fusion (`projects/shared/src/mekong_shared/config.py`)                                                                                                                                                 | Optional `FLOOD_HUB_API_KEY`                                                                                                                                        | Free / quota-limited API                                                                                                                              |
| **Firebase Authentication**                       | Firebase Auth                                           | Optional officer sign-in on `/assistant` (`officer`/`admin` custom claims or `OFFICER_ALLOWED_EMAILS` allowlist)                                                                                                               | `FIREBASE_PROJECT_ID`                                                                                                                                               | Free up to 50k MAUs                                                                                                                                   |

### 2.2 Implemented in Codebase — Not Deployed in Live Demo

The repository includes full serverless Google Cloud adapters and an end-to-end IaC/deploy script ([`projects/scripts/deploy_gcp.sh`](../projects/scripts/deploy_gcp.sh)), which are **inactive** unless explicitly deployed (`DRY_RUN=0 ./projects/scripts/deploy_gcp.sh`):

| Google Cloud Service                   | Service ID                                                     | Code / Script Location                                               | Purpose                                                                                                                                                        |
| :------------------------------------- | :------------------------------------------------------------- | :------------------------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Cloud Run**                          | `run.googleapis.com`                                           | `deploy_gcp.sh`, `backend/Dockerfile`, `bot/Dockerfile`              | Serverless hosting for FastAPI backend and Telegram webhook handler                                                                                            |
| **Cloud Firestore (Native)**           | `firestore.googleapis.com`                                     | `projects/shared/src/mekong_shared/firestore_repo.py`                | Document persistence (`ENVIRONMENT=production` default when `REPOSITORY_BACKEND` is unset)                                                                     |
| **Cloud Storage (GCS)**                | `storage.googleapis.com`                                       | `projects/shared/src/mekong_shared/audio_store.py` (`GCSAudioStore`) | Immutable MP3 voice-note storage + optional CDN (`AUDIO_CDN_BASE_URL`)                                                                                         |
| **Cloud SQL (PostgreSQL)**             | `sqladmin.googleapis.com`                                      | `deploy_gcp.sh` (`USE_CLOUD_SQL=1`)                                  | Optional managed PostgreSQL alternative to Firestore                                                                                                           |
| **Artifact Registry & Cloud Build**    | `artifactregistry.googleapis.com`, `cloudbuild.googleapis.com` | `deploy_gcp.sh`                                                      | Remote Docker image builds and storage                                                                                                                         |
| **Cloud Scheduler**                    | `cloudscheduler.googleapis.com`                                | `deploy_gcp.sh`                                                      | Managed 15-min telemetry/patrol HTTP triggers with OIDC auth (`OIDC_AUDIENCE`, `SCHEDULER_SERVICE_ACCOUNT_EMAIL`)                                              |
| **Cloud Tasks**                        | `cloudtasks.googleapis.com`                                    | `projects/shared/src/mekong_shared/tasks.py`                         | Asynchronous dispatch/work queues (`CLOUD_TASKS_QUEUE`, `CLOUD_TASKS_DISPATCH_QUEUE`)                                                                          |
| **Secret Manager**                     | `secretmanager.googleapis.com`                                 | `deploy_gcp.sh`                                                      | Stores runtime secrets (`ADMIN_TOKEN`, `TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY`, etc.)                                                                           |
| **BigQuery**                           | `bigquery`                                                     | `projects/shared/src/mekong_shared/verification.py`                  | Optional telemetry/alert/calibration export (`BIGQUERY_PROJECT`, `BIGQUERY_DATASET`)                                                                           |
| **Cloud Trace / Monitoring / Logging** | `cloudtrace`, `monitoring`, `logging`                          | `projects/shared/src/mekong_shared/telemetry.py`                     | OpenTelemetry tracing (`ENABLE_CLOUD_TRACE=true` or `OTEL_EXPORTER_OTLP_ENDPOINT`) and custom SLO metric (`custom.googleapis.com/mekongpulse/tts_unavailable`) |

---

## 3. Live Production Infrastructure (Hybrid Topology)

Because the live demo avoids GCP compute/database billing, production runs as a **split hybrid architecture**:

### 3.1 Frontend Edge (Firebase Hosting)

- **URL:** `https://ai-builder-cup-9f8cd.web.app` (also `https://ai-builder-cup-9f8cd.firebaseapp.com`)
- **Build Mode:** Static export (`NEXT_OUTPUT=export`, `trailingSlash: true`) of Next.js 14 (`projects/frontend`).
- **Offline / Rural 3G Layer:** Service worker (`projects/frontend/public/sw.js`, `v3`) caches app shells, `GET` API responses, and Khmer MP3 audio files; drops `Content-Type` on `GET` requests to avoid CORS preflight overhead; switches to a light basemap under `Save-Data`.
- **Static Replay Asset:** `projects/frontend/public/replay/wet-2026.json` is served directly from Firebase Hosting CDN for the 2026 wet-season backtest scrubber.

### 3.2 Backend & Bot Host (`labyrinth.ts`)

Defined in [`projects/docker-compose.server.yml`](../projects/docker-compose.server.yml) + [`projects/docker-compose.vertex.yml`](../projects/docker-compose.vertex.yml):

| Container                      | Image / Build                                             | Port / Network                       | Persistence / Mounts                                                           | Role                                                                                                                                    |
| :----------------------------- | :-------------------------------------------------------- | :----------------------------------- | :----------------------------------------------------------------------------- | :-------------------------------------------------------------------------------------------------------------------------------------- |
| `mekongpulse-server-db-1`      | `postgres:16-alpine`                                      | Internal Compose network (`db:5432`) | Named volume `pgdata:/var/lib/postgresql/data`                                 | Stores stations, observations, weather, 1,661 communes, risk snapshots, subscriptions, patrol runs, alerts, field reports, watch runs   |
| `mekongpulse-server-backend-1` | `projects/backend/Dockerfile` (`python:3.12-slim` + `uv`) | Loopback only `127.0.0.1:8080:8080`  | `./data/audio:/app/data/audio`, `/home/ruined/mekongpulse/secrets:/secrets:ro` | FastAPI REST API, risk/evidence engine, Gemini officer assistant, Earth Engine satellite endpoint, serves cached MP3s at `/audio/<key>` |
| `mekongpulse-server-bot-1`     | `projects/bot/Dockerfile` (`--profile bot`)               | Internal Compose network             | `./data/audio:/app/data/audio`, `/home/ruined/mekongpulse/secrets:/secrets:ro` | Single-instance Telegram polling bot (`@MekongPulseBot`) for bilingual onboarding, GPS pins, voice questions, `/report`, `/watch`       |

> **Why `labyrinth` runs with `ENVIRONMENT=staging`:** In `projects/shared/src/mekong_shared/config.py`, `repository.py`, and `backend/app.py`, `ENVIRONMENT=production` defaults persistence to Firestore, switches audio storage to `GCSAudioStore`, and unmounts `/audio` static files. Keeping `ENVIRONMENT=staging` on `labyrinth` keeps PostgreSQL + local `/audio` working with zero GCS dependency.

### 3.3 Ingress, Networking & Security

- **Cloudflare Zero Trust Tunnel:** Maps public hostname `https://mekongpulse-api.labyrinth.buzz` → `http://127.0.0.1:8080`. No direct public ports are exposed on `labyrinth`.
- **CORS:** Restricted to `https://ai-builder-cup-9f8cd.web.app,https://ai-builder-cup-9f8cd.firebaseapp.com` (`CORS_ORIGINS`).
- **Auth & Rate Limits:**
  - Scheduler/admin routes (`/api/v1/patrol/run`, `/api/v1/digest/send`): Bearer `ADMIN_TOKEN` (or GCP OIDC when configured).
  - Officer dashboard (`/api/v1/officer/login`, watch approvals): HMAC signed session (`OFFICER_PASSCODE`, 12h TTL) or Firebase Auth allowlist.
  - Per-IP rate limits (`config.py`): field reports `5/min`, advisor `20/min`, assess `30/min`, audio `10/min`, satellite `15/min`.
- **Optional Cache / Lock Store:** `REDIS_URL` (falls back gracefully to in-process/DB locking when unset).

### 3.4 Scheduled Jobs (Host Cron on `labyrinth`)

- **Every 15 minutes (`*/15 * * * *`):** [`projects/scripts/server_sync.sh`](../projects/scripts/server_sync.sh) → `POST /api/v1/patrol/run`. Runs full telemetry + weather ingestion, scores all 1,661 communes, dispatches debounced alerts, and pre-warms Khmer MP3 voice notes for escalated communes (bounded by `MAX_PREWARM_COMMUNES`).
- **Daily 07:00 ICT (`0 7 * * *`):** [`projects/scripts/server_digest.sh`](../projects/scripts/server_digest.sh) → `POST /api/v1/digest/send`. Posts the bilingual daily basin digest to the configured Telegram channel.

---

## 4. Local Development & Staging Environments

Switch active local `.env` symlink with [`projects/scripts/switch_env.sh`](../projects/scripts/switch_env.sh) (`development` | `staging` | `production`):

| Mode                               | Command                                                                                                | Database                                                                          | Audio Storage                 | Bot Mode                   | URLs                                                                                     |
| :--------------------------------- | :----------------------------------------------------------------------------------------------------- | :-------------------------------------------------------------------------------- | :---------------------------- | :------------------------- | :--------------------------------------------------------------------------------------- |
| **Local Development**              | `./projects/scripts/run_dev.sh [--bot]`                                                                | Local PostgreSQL container (`pg_db:5432`, DB `mekongpulse`) or in-memory fallback | Local `./projects/data/audio` | Polling (optional `--bot`) | API `http://localhost:8080`, Web `http://localhost:3000`                                 |
| **Local Containerized Staging**    | `docker compose -f projects/docker-compose.yml [--profile bot] up --build`                             | Host `pg_db` via `host.docker.internal:5432/mekongpulse_staging`                  | Local `./projects/data/audio` | Polling (`--profile bot`)  | API `http://localhost:8080`, Web `http://localhost:3000`                                 |
| **Ad-Hoc Free Tunnel**             | `cloudflared tunnel --url http://localhost:8080 --protocol http2`                                      | Local `pg_db`                                                                     | Local `./projects/data/audio` | Polling                    | Ephemeral `*.trycloudflare.com` + Firebase Hosting                                       |
| **Self-Hosted Live (`labyrinth`)** | `docker compose -f docker-compose.server.yml -f docker-compose.vertex.yml --profile bot up -d --build` | Dedicated `postgres:16-alpine` container (`pgdata`)                               | Local `./data/audio`          | Polling (`--profile bot`)  | API `https://mekongpulse-api.labyrinth.buzz`, Web `https://ai-builder-cup-9f8cd.web.app` |

---

## 5. External Non-Google Data & Messaging Services

| Provider                          | Endpoint                                                                                                                  | Usage & Frequency                                                                                                                                                               | Cost                                      |
| :-------------------------------- | :------------------------------------------------------------------------------------------------------------------------ | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | :---------------------------------------- |
| **Mekong River Commission (MRC)** | `https://api.mrcmekong.org/api/v1` (live telemetry) & `https://ffw.mrcmekong.org/fetchwet_new.php` (historical backtests) | 11 Cambodian river gauges polled every 15 min with QC & adjacent-station failover                                                                                               | Free public feed                          |
| **Open-Meteo**                    | `api.open-meteo.com/v1`, `ensemble-api.open-meteo.com/v1`, `flood-api.open-meteo.com/v1`                                  | 10-day precipitation, deep soil moisture, multi-model ensembles (WeatherNext / ECMWF IFS / GFS), and GloFAS v4 river discharge (refreshed hourly, `WEATHER_REFRESH_MINUTES=60`) | Free tier (optional `OPEN_METEO_API_KEY`) |
| **Telegram Bot API**              | `api.telegram.org`                                                                                                        | Farmer/officer onboarding, GPS location lookups, voice notes, `/report`, `/watch`, and broadcast channel posts                                                                  | Free                                      |
| **Cloudflare Tunnel**             | Cloudflare Zero Trust                                                                                                     | Stable HTTPS ingress to `labyrinth` loopback `:8080`                                                                                                                            | Free tier                                 |

---

## 6. Deployment & Operations Quick Reference

```bash
# 1. Deploy backend + bot updates on labyrinth.ts
ssh labyrinth 'cd ~/mekongpulse && git pull && cd projects && docker compose -f docker-compose.server.yml -f docker-compose.vertex.yml --profile bot up -d --build'

# 2. Deploy static PWA dashboard to Firebase Hosting (against live labyrinth API)
cd projects && DRY_RUN=0 ./scripts/deploy_web_firebase.sh https://mekongpulse-api.labyrinth.buzz

# 3. Verify live API health
curl -fsS https://mekongpulse-api.labyrinth.buzz/api/v1/health | python3 -m json.tool

# 4. Preview full-GCP serverless deployment plan (dry-run by default)
./projects/scripts/deploy_gcp.sh
```

---

## 7. Cost & Billing Exposure Summary

- **Zero-cost in current setup:** Firebase Hosting (Spark tier), PostgreSQL on `labyrinth`, local MP3 audio cache, Cloudflare Tunnel, Telegram Bot API, MRC Telemetry, Open-Meteo.
- **Primary variable GCP cost drivers:**
  1. **Vertex AI (`aiplatform.googleapis.com`):** Gemini text/multimodal calls (officer assistant, radar second opinion, advisor evals) and **Gemini TTS audio output tokens** (`gemini-3.8-flash-lite-tts`, including 15-min patrol pre-warming on tier escalations).
  2. **Google Earth Engine (`earthengine.googleapis.com`):** Free if registered as non-commercial; billable per EECU-hour if on a commercial billing account (especially batch runs like `build_sar_ground_truth.py`).
  3. **Any manually provisioned resources from `deploy_gcp.sh`:** Idle Cloud SQL, Cloud Run with `min-instances >= 1`, Artifact Registry images, or Cloud Monitoring/Logging ingestion.
- **How to audit monthly charges:** In Google Cloud Console → **Billing → Reports**, filter by month and set **Group by: SKU** to isolate exact Vertex AI / Earth Engine / Compute line items.
