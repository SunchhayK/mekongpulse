# MekongPulse (មេគង្គភលស៍)

Commune-level flood early warning and crop-stage agricultural advisory system for Cambodia across the Mekong, Bassac, Tonle Sap, Sekong, and western tributary basins.

[Live dashboard](https://ai-builder-cup-9f8cd.web.app) · [API health](https://mekongpulse-backend-bjaa3dcqpa-as.a.run.app/api/v1/health) · [Telegram bot (`@mekongpulse_bot`)](https://t.me/mekongpulse_bot) · [Infrastructure docs](docs/infrastructure.md) · [Changelog](projects/CHANGELOG.md)

Winner, Most Impactful Solution at the Google Cloud AI Builder Cup 2026 Grand Finale (Singapore, 4 Dec 2026, Team ByteLab).

## Overview

MekongPulse tracks 11 Mekong River Commission gauges every 15 minutes and scores flood risk for all 1,661 Cambodian communes. Deterministic hydrological and elevation rules set every risk tier (`NORMAL`, `ADVISORY`, `WARNING`, `DANGER`). Gemini never sets or overrides a risk tier; it handles officer Q&A with tool-calling guards, Khmer voice synthesis and speech-to-text, and an advisory Sentinel-1 radar second opinion.

Farmers and commune chiefs receive spoken Khmer voice bulletins and crop-stage directives on Telegram. Provincial officers use a bilingual Next.js web console with Google Maps, 7 to 14 day hydrographs, Google Earth Engine flood overlays, and a human-in-the-loop watch approval inbox before public broadcasts go out.

## Features

- **Basin telemetry and failover.** Polls 11 Cambodian MRC river gauges every 15 minutes with range and spike quality checks, adjacent-station hydraulic failover, and a 72-hour cache fallback.
- **Commune-level flood risk and forecasts.** Scores all 1,661 MEF communes across four risk tiers by combining river levels, Copernicus DEM ground elevation, Open-Meteo 10-day rainfall and soil moisture, GloFAS v4 discharge, and Google Flood Hub forecasts with a 0 to 100 confidence score.
- **Stage-aware crop directives.** Generates deterministic Khmer and English field actions for rice (`TILLERING`, `VEGETATIVE`, `FLOWERING`, `RIPENING`, or derived from a planting date), vegetables, and livestock.
- **Pure-Khmer voice bulletins.** Synthesizes content-addressed Khmer MP3 voice notes via Vertex AI Gemini TTS, caches them in Cloud Storage, and pairs them with Telegram HTML broadcasts and CAP 1.2 alerts.
- **Autonomous patrol and daily digests.** Runs single-flight 15-minute patrols with 6-hour per-commune debouncing, lets strict escalations break through, and sends a 07:00 ICT daily bilingual digest.
- **Web GIS console and offline PWA.** Bilingual (`km`/`en`) Next.js 14 app with a clustered Google Maps basin view, 7 to 14 day hydrographs with P25 to P75 uncertainty bands, CSV export, and a service worker built for rural 3G connections.
- **Satellite flood inspector and radar second opinion.** Renders on-demand Google Earth Engine Sentinel-1 SAR flood extent, Dynamic World 10m water probability, and Sentinel-2 optical imagery per commune. Gemini compares dry-season and latest SAR thumbnails against the official risk tier and queues an officer watch run when radar shows more water than predicted.
- **Officer assistant and watch inbox.** Provides a tool-calling Gemini assistant with Khmer and English voice input, plus an approval inbox protected by signed passcode sessions or Firebase Auth before posting to Telegram.

## Architecture

![MekongPulse Google Cloud architecture](docs/diagrams/architecture-v2.png)

The monorepo splits into four packages under `projects/`:

| Package | Path | Responsibility |
| --- | --- | --- |
| `mekong-shared` | [`projects/shared`](projects/shared) | Telemetry ingestion, sensor QC, risk engine, agronomy rules, Gemini TTS/STT, Earth Engine, persistence adapters (PostgreSQL, Firestore, in-memory), and sentinel patrol. |
| `mekong-backend` | [`projects/backend`](projects/backend) | FastAPI REST API, Telegram webhook handler, officer auth, watch inbox, rate limiting, and scheduler/task endpoints. |
| `mekong-bot` | [`projects/bot`](projects/bot) | Telegram bot flows (bilingual onboarding, GPS pin lookup, crop subscriptions, voice Q&A, `/report`, `/watch`) and officer agent tools. |
| `mekong-frontend` | [`projects/frontend`](projects/frontend) | Next.js 14 bilingual PWA with Google Maps, hydrographs, satellite inspector, audio player, and officer console. |

See [`docs/infrastructure.md`](docs/infrastructure.md) for the complete Google Cloud deployment inventory, Cloud Scheduler and Cloud Tasks topology, and warm self-hosted standby setup.

## Tech stack

| Layer | Technologies |
| --- | --- |
| Backend and domain | Python 3.12, FastAPI, Pydantic v2, `uv`, `asyncpg`, Shapely |
| Frontend | Next.js 14, React 18, TypeScript, `next-intl`, Google Maps JS API, Bun |
| Bot and AI | `python-telegram-bot`, Vertex AI Gemini (`gemini-3.8-flash`, `gemini-3.8-flash-lite-tts`), Google ADK |
| Data and GIS | MRC Telemetry API, Open-Meteo, GloFAS v4, Google Flood Hub, Google Earth Engine (Sentinel-1/2, Dynamic World) |
| Cloud and storage | Cloud Run (`asia-southeast1`), Cloud Firestore, Cloud Storage, Cloud Scheduler, Cloud Tasks, Secret Manager, Firebase Hosting, PostgreSQL (local/staging) |

## Repository layout

```text
mekongpulse/
├── projects/
│   ├── shared/        # Core domain engine, risk scoring, TTS/STT, Earth Engine, persistence
│   ├── backend/       # FastAPI gateway, webhook, officer auth, scheduler endpoints
│   ├── bot/           # Telegram bot and officer agent
│   ├── frontend/      # Next.js 14 bilingual PWA
│   ├── analytics/     # BigQuery schemas, threshold calibration SQL, SAR verifier CLI
│   ├── data/          # Station roster, 1,661-commune gazetteer, local audio cache
│   ├── infra/         # Cloud Armor policy and monitoring configs
│   ├── scripts/       # Dev runner, env switcher, DB init, backtests, deploy scripts
│   ├── BENCHMARKS.md  # Measured API, sync, TTS, and frontend timings
│   └── CHANGELOG.md   # Monorepo release history
├── docs/
│   ├── diagrams/      # PlantUML sources and rendered architecture diagrams
│   ├── evidence/      # Facts table, 2026 wet-season backtest, LLM evals, figures, notebook
│   └── infrastructure.md
└── research/          # Domain research and Cambodia flood context
```

## Getting started

### Prerequisites

- Python 3.12 and [`uv`](https://docs.astral.sh/uv/)
- [Bun](https://bun.sh/) (for the Next.js frontend)
- PostgreSQL 16 (or Docker with a local `pg_db` container) for local persistence
- Optional API keys for full features: Gemini API key or Vertex AI credentials, Telegram bot token, Google Maps JS API key, and a Google Earth Engine project

### 1. Clone and install dependencies

```bash
git clone git@github.com:SunchhayK/mekongpulse.git
cd mekongpulse

# Install Python workspace dependencies (shared, backend, bot)
cd projects && uv sync

# Install frontend dependencies
cd frontend && bun install
```

### 2. Configure environment variables

All Python services and Docker Compose read `projects/.env`, which symlinks to a local environment preset (`.env.development`, `.env.staging`, or `.env.production`, all gitignored).

Create `projects/.env.development` with at least:

```env
ENVIRONMENT=development
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/mekongpulse
ADMIN_TOKEN=dev-admin-token
OFFICER_PASSCODE=dev-officer-passcode
PUBLIC_BASE_URL=http://localhost:8080

# Optional: enables AI assistant, Khmer TTS/STT, Telegram bot, and Earth Engine
GEMINI_API_KEY=
TELEGRAM_BOT_TOKEN=
EARTH_ENGINE_PROJECT=
```

Point `projects/.env` at the development preset:

```bash
./projects/scripts/switch_env.sh development
```

For the frontend, copy `projects/frontend/.env.example` to `projects/frontend/.env.local` and set `NEXT_PUBLIC_API_BASE_URL` and `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY`.

If you use a local PostgreSQL Docker container named `pg_db`, create the development and staging databases (tables initialize automatically on first boot):

```bash
./projects/scripts/init_db.sh
```

### 3. Run locally

Start the FastAPI backend (`http://localhost:8080`) and Next.js dashboard (`http://localhost:3000`) together:

```bash
./projects/scripts/run_dev.sh
```

Pass `--bot` to also start the Telegram bot in long-polling mode:

```bash
./projects/scripts/run_dev.sh --bot
```

Press `Ctrl+C` to stop all processes.
