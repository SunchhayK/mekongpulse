# Changelog

All notable changes to the MekongPulse monorepo. Versions follow [SemVer](https://semver.org/); each package under `projects/` is versioned independently.

## [Unreleased]

### Added

- `shared` (`earth_engine.py`, `satellite_inspector.py`, `adk_tools.py`, `adk_agent.py`, `watch.py`): added `EarthEngineService.get_flood_thumbnails()` (dry-season and latest Sentinel-1 VV PNGs), `SatelliteInspector` (Gemini multimodal second opinion with strict JSON validation, `inconclusive` fallback, and `StateStore` caching per commune, radar date, and tier), the officer agent's `inspect_satellite` tool, and a `satellite_mismatch` watch trigger.
- `backend` (`app.py`, `routers/communes.py`, `routers/officer.py`): added rate-limited `GET /api/v1/communes/{code}/satellite/opinion`; `more_water_than_predicted` queues a deduplicated watch run for officer review.
- `frontend` (`SatelliteOpinionCard.tsx`, `CommuneSatelliteMap.tsx`, `WatchRuns.tsx`, `satellite-opinion.ts`, `api.ts`, `en.json`, `km.json`): added the "Gemini second opinion" card with agreement badge, bilingual summary, confidence, caveats, and a note that it does not change the official risk level.

## [0.24.0] — 2026-11-29

Expanded Cambodia's hydrological gauge network and watershed gating (FR-01), hardened multi-crop agronomic directives (FR-02), hardened Sentinel dispatch reliability (FR-06), hardened mobile GIS, hydrograph, nav, and CSV exports (FR-07), hardened backend authentication, rate limits, and input bounds (NFR-01), and hardened the frontend PWA for rural 3G and offline resilience (NFR-02). Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.17.0, `backend` — 0.12.0, `bot` — 0.10.0, `frontend` — 0.18.0.

### Added

- `shared` — 0.17.0 (`data/stations.json`, `scripts/build_gazetteer.py`, `data/commune_gazetteer_2025.json`):
  - Added 3 live Cambodian MRC stations — Siempang (`430102`, Sekong), Kamrieng (`550106`, Stung Kamrieng), and Phnom Koy (`550107`, Stung Koy) — with empirical 1984–2025 GloFAS v4 discharge percentiles, and snapped Koh Khel (`033402`) to the Chaktomuk/Mekong mainstem GloFAS cell (`11.175, 105.175`, `p50=7463.5 m³/s`).
  - Backfilled all 117 post-2018 polygonless communes with district/province representative centroids (`has_boundary: false`), nearest-station assignments across all 11 stations, and Copernicus DEM GLO-90 ground elevations (`1,661/1,661` scorable communes).
  - Added `get_failover_offset_updated_at()` across `Repository`, `MemoryRepository`, `PostgresRepository`, and `FirestoreRepository`.
- `shared` — 0.17.0 (`agronomy.py`, `bulletin.py`, `config.py`):
  - Added dedicated `FLOWERING` rice directives, `ADVISORY` watch directives across all rice stages, `VEGETABLES`, and `LIVESTOCK` (never falling back to `MONITOR_NORMAL_OPERATIONS`), `cambodia_today()` (ICT, UTC+7), and spoken Khmer TTS templates.
  - Added `officer_allowed_emails` (with `officer_allowed_email_set`) and per-IP rate-limit settings (`assess_rate_limit_per_min`, `assess_audio_rate_limit_per_min`, `satellite_rate_limit_per_min`).
- `shared` — 0.17.0 (`cache.py`, `models.py`, `repository.py`, `memory_repo.py`, `postgres_repo.py`, `firestore_repo.py`, `sentinel.py`):
  - Added atomic `acquire_lock()` / `release_lock()` on `StateStore`, single-flight locking in `SentinelPatrol.run()`, optional `crop_type` and `crop_stage` on `SentinelAlert`, `update_patrol_run()` across all repository adapters, and int-compatible `DispatchResult`.
- `backend` — 0.12.0 (`routers/communes.py`, `problems.py`): added per-IP rate limiting with `Retry-After` on `POST /api/v1/communes/{code}/assess` (general + tighter audio tier) and `GET /api/v1/communes/{code}/satellite`.
- `bot` — 0.10.0 (`dispatcher.py`): added tag-aware Telegram HTML truncation with plain-text fallback on `BadRequest`, bounded async retry on `429 RetryAfter`, and automatic `Forbidden` dead-chat subscription pruning.
- `frontend` — 0.18.0 (`basin-map-utils.ts`, `hydrograph-utils.ts`, `risk-list-utils.ts`, `pwa-utils.ts`, `BottomNav.tsx`, `public/icon-{192,512}.png`, `src/lib/__tests__/*.test.ts`, `package.json`):
  - Added zero-dependency `bun test` suite covering CSV exports, risk-list pagination/filtering, map clustering/hit-testing, hydrograph touch/fallback, API client headers/timeouts/events, service worker caching/eviction, PWA manifest/icons, Save-Data basemaps, and offline local commune search.
  - Extracted shared mobile `BottomNav` rendered on `/`, `/commune`, and `/assistant`, added low-zoom (`<= 8`) elevated commune clustering on `BasinMap`, generated 192×192 and 512×512 PNG PWA icons wired into `manifest.webmanifest`, and added 1:1 EN/KH keys (`Map.clusterTooltip`, `RiskList.loadMore`, `RiskList.showingOf`).

### Changed

- `shared` — 0.17.0 (`risk.py`, `pipeline.py`, `evidence.py`, `adk_tools.py`, `bulletin.py`, `stations.py`): replaced hardcoded `_ZERO_GAUGE` with `stations.json` lookup, added watershed/corridor gating (`COASTAL_PROVINCES` + `RIVER_INFLUENCE_MAX_KM = 80.0`), added 7-day rolling failover offset refresh and 72-hour cache cap, and passed roster fallback stages on on-demand `mrc.fetch_station()` calls.
- `shared` — 0.17.0 (`agronomy.py`, `sentinel.py`, `adk_tools.py`, `digest.py`, `memory_repo.py`, `firestore_repo.py`, `postgres_repo.py`): extended `_multiday_prep_directive()` to 3–14 days, forwarded `rain_7d_mm` to `_evaluate_livestock()`, interpolated rainfall/lead-time figures into Khmer directives, persisted `PatrolRun` before dispatch, grouped by `(crop_type, crop_stage)`, restricted `touch_notified()` to confirmed deliveries, and added optional `crop_type` to `evaluate_crop_directive()`.
- `backend` — 0.12.0 (`app.py`, `routers/communes.py`, `routers/alerts.py`, `routers/patrol.py`): added optional `crop_type` on `AssessRequest`, reused `find_stage_advances()` in `/digest/stage-advance`, shared `StateStore` across `Pipeline` and `SentinelPatrol`, and returned clean `skipped` responses for overlapping patrol runs.
- `bot` — 0.10.0 (`service.py`, `dispatcher.py`): forwarded subscriber `crop_type` in `/risk`, included `crop_type`/`crop_stage` in Cloud Tasks dispatch `dedup_key`s, and returned `DispatchResult`.
- `frontend` — 0.18.0 (`BasinMap.tsx`, `basin-map.css`, `page.tsx`, `layout.tsx`, `RiskList.tsx`, `HydrographChart.tsx`, `csv.ts`, `api.ts`, `public/sw.js`, `OfflineBanner.tsx`, `AlertLog.tsx`, `CommuneSatelliteMap.tsx`, `CommuneSearch.tsx`):
  - Wired `tierFilter` into `BasinMap`, made `NORMAL` communes tappable with 22 px hit radius and 44x44 px station targets, added `RiskList` pagination beyond 100 rows and filtered CSV export with forecast/confidence/reason/drivers columns and UTF-8 BOM, and added responsive DPR sizing, pointer/touch scrub, and `drawRoundRect` fallback to `HydrographChart`.
  - Omitted `content-type` header on `GET` requests in `api.ts` (eliminating CORS `OPTIONS` preflight round-trips on 3G), added `AbortController` timeouts (15s default, 60s for slow audio/AI/GEE endpoints), and dispatched `mekongpulse:online-live` on live responses to clear `OfflineBanner`.
  - Upgraded `public/sw.js` to `CACHE_VERSION = "v3"`, precached `/km/assistant/` and `/en/assistant/`, cached `/api/v1/alerts/log` and `/api/v1/communes/search`, scoped `POST /assess` cache keys by `crop_stage`, `crop_type`, and `with_audio`, and added bounded cache eviction (`MAX_DATA_ENTRIES = 120`, `MAX_AUDIO_ENTRIES = 30`).
  - Aligned `layout.tsx` `viewport.themeColor` (`#213a63`) with `manifest.webmanifest`, deferred `AlertLog` fetch until opened, defaulted `CommuneSatelliteMap` to `"light"` under `Save-Data`, and wired local `riskRows` search fallback into `CommuneSearch`.

### Security

- `backend` — 0.12.0 (`deps.py`, `officer_auth.py`, `routers/officer.py`, `routers/telegram.py`): hardened `client_ip_for()` (`CF-Connecting-IP` / rightmost `X-Forwarded-For` hop), enforced Firebase `officer`/`admin` claims or `OFFICER_ALLOWED_EMAILS`, made `require_admin()` fail closed (`503`) in production, domain-separated session HMAC subkey, ignored client-spoofed login identity, locked `PasscodeRateLimiter`, and used `hmac.compare_digest` for Telegram webhook secrets.
- `frontend` — 0.18.0 (`csv.ts`): neutralized CSV formula injection (`=`, `+`, `-`, `@`, `\t`, `\r` prefixed with `'`).

### Fixed

- `shared` — 0.17.0 (`agronomy.py`, `digest.py`, `memory_repo.py`, `firestore_repo.py`, `postgres_repo.py`): lowered `HOLD_CHEMICAL_FERTILIZER` volumetric soil saturation threshold to `>= 42.0`, skipped future planting dates (`days < 0`), cleared `crop_stage` when switching off `RICE`, and preserved `subscribed_at` on Firestore updates.
- `backend` — 0.12.0 (`routers/communes.py`, `routers/telemetry.py`, `app.py`): bounded `FieldReportCreate`, `/communes/search`, and `/telemetry/hydrograph/{station_id}`; shared a single `StateStore` with `Pipeline`.
- `frontend` — 0.18.0 (`CommuneSatelliteMap.tsx`): preserved pan/zoom when switching basemaps and updated Earth Engine overlay opacity via `ImageMapType.setOpacity()`.

## [0.23.0] — 2026-11-29

Added an interactive commune geographic state & satellite flood-extent view powered by Google Earth Engine (Sentinel-1 SAR all-weather flood detection, Google Dynamic World 10m surface water/flooded vegetation, and Sentinel-2 Harmonized recent optical imagery) clipped to each commune's official boundary polygon over a Google Maps satellite/hybrid basemap. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.16.0, `backend` — 0.11.0, `bot` — 0.9.0, `frontend` — 0.17.0.

### Added

- `shared` — 0.16.0 (`earth_engine.py`, `spatial.py`, `config.py`, `pyproject.toml`):
  - Added `EarthEngineService`, `CommuneSatelliteState`, `SatelliteStats`, and `SatelliteLayer` with lazy thread-safe `ee.Initialize()`, `StateStore` caching, Sentinel-1 SAR flood-vs-dry-baseline + JRC permanent-water analysis, Dynamic World V1 water probability, and Sentinel-2 Harmonized true-color tile generation.
  - Added `boundary_geometry()`, `boundary_geojson()`, `bbox()`, and `area_sq_km()` on `Gazetteer` (with centroid bbox fallback for post-2018 polygonless communes).
  - Added `EARTH_ENGINE_*` settings and `resolved_earth_engine_project` on `Settings`, plus `earthengine-api>=1.4` and `google-auth>=2.35` dependencies.
- `backend` — 0.11.0 (`app.py`, `routers/communes.py`): added `GET /api/v1/communes/{commune_code}/satellite` and wired `app.state.earth_engine` into `create_app()`.
- `frontend` — 0.17.0 (`CommuneSatelliteMap.tsx`, `commune-satellite-map.css`, `commune/page.tsx`, `lib/api.ts`, `en.json`, `km.json`): added the interactive commune satellite & flood-extent panel with detected flooded area metrics, Google Maps Hybrid/Satellite/Terrain/Light basemap switcher, commune boundary GeoJSON outline, Earth Engine layer switcher + opacity slider, and 1:1 EN/KH translations.

## [0.22.1] — 2026-11-29

Fixed the Gemini TTS spoken-prompt leak, Khmer pronunciation/joiner handling, stale-cached Markdown rendering on Firebase Hosting, and cut end-to-end voice/dialog latency and API cost. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.15.1, `backend` — 0.10.0, `bot` — 0.9.0, `frontend` — 0.16.1.

### Fixed

- `shared` — 0.15.1 (`tts.py`, `bulletin.py`, `pipeline.py`, `sentinel.py`): restored the concise English TTS directorial line so Gemini TTS never speaks the instruction aloud in Khmer; removed `\u200D` (ZWJ) stripping and preserved newline sentence pauses in `sanitize_khmer_tts()`; spaced `មេគង្គ ភលស៍` for clean Khmer tokenization; shortened the spoken Khmer voice script to ~15–20 seconds and skipped the redundant `polish_khmer` LLM hop on the hot path; bumped `AUDIO_CACHE_VERSION` to `v5`, added a zero-cost `audio_store.head()` probe when `with_audio=False`, and raised `MAX_PREWARM_COMMUNES` from `3` to `15`.
- `frontend` — 0.16.1 (`AssessmentDialog.tsx`, `lib/api.ts`, `VoicePlayer.tsx`, `WatchRuns.tsx`, `AlertLog.tsx`, `commune/page.tsx`, `globals.css`, `firebase.json`, `public/sw.js`): made commune map popups load text and cached audio immediately (`withAudio: false`, ~150ms) with on-demand voice synthesis; normalized `• ` bullets to Markdown `- ` lists for semantic `<ul><li>` rendering; added `Cache-Control: no-cache, must-revalidate` for HTML pages in `firebase.json` and bumped `sw.js` `CACHE_VERSION` to `v2`.

## [0.22.0] — 2026-11-29

Restructured flood bulletins, Telegram broadcasts, and Khmer voice synthesis for strict language purity, plain-language readability for farmers and officers, direct commune deeplinks, and zero English voice-switching in Khmer audio. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.15.0, `backend` — 0.10.0, `bot` — 0.9.0, `frontend` — 0.16.0.

### Added

- `shared` — 0.15.0 (`bulletin.py`, `models.py`): added `build_voice_script_template()`, `build_voice_script()`, `sanitize_khmer_tts()`, `to_khmer_digits()`, `markdown_to_telegram_html()`, `format_bilingual_broadcast()`, `format_cambodia_time()`, and `commune_deeplink()`; added optional `voice_script_kh` on `AssessmentResult` and `english_bulletin` on `SentinelAlert`.

### Changed

- `shared` — 0.15.0 (`bulletin.py`, `tts.py`, `pipeline.py`, `adk_tools.py`, `adk_agent.py`, `digest.py`, `sentinel.py`):
  - Separated written Markdown bulletins (action-first bullets, plain-language water margins, cm/hr river movement, qualitative rain intensity, forecast reliability, Cambodia ICT time, `Mekong Pulse (មេគង្គភលស៍)` branding, and direct `/km/commune?code=` / `/en/commune?code=` deeplinks) from 100% pure-Khmer spoken TTS voice scripts (`មេគង្គភលស៍` only, zero Latin letters, Khmer numerals, stepped `ទីមួយ/ទីពីរ/ទីបី` actions).
  - Switched Gemini TTS prompt to pure Khmer and bumped `AUDIO_CACHE_VERSION` from `v3` to `v4`.
  - Upgraded `draft_status_update()`, `publish_to_channel()`, and `build_digest()` to use pure-language blocks, Cambodia-style Khmer-first bilingual separator (`━━━━━━━━━━━━━━━`), and direct commune deeplinks.
- `backend` — 0.10.0 (`routers/officer.py`, `routers/watch.py`) and `bot` — 0.9.0 (`app.py`, `dispatcher.py`, `handlers.py`, `service.py`): rendered Telegram broadcasts and replies via safe HTML (`parse_mode="HTML"`, `disable_web_page_preview=True`) with Cambodia-style bilingual separation and overflow-safe voice captions.
- `frontend` — 0.16.0 (`VoicePlayer.tsx`, `WatchRuns.tsx`, `AlertLog.tsx`, `commune/page.tsx`, `lib/api.ts`, `globals.css`): rendered structured Markdown transcripts and drafts via `react-markdown` + `remark-gfm` while preserving Khmer typography and Byte Lab palette styling.

## [0.21.0] — 2026-11-29

Expanded flood forecasting from 48 hours to 7–14 days with multi-source hydrological and meteorological ensembles (Open-Meteo GloFAS v4, WeatherNext 3 / ECMWF IFS / GFS ensembles, and fixed Google Flood Hub v1 integration), replaced the heuristic 3-level confidence label with a stabilized 0–100 data-driven confidence score and per-factor attribution, and extended the dashboard hydrograph and evidence views with forecast curves, P25–P75 uncertainty bands, and daily outlooks. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.14.0, `backend` — 0.9.0, `bot` — 0.8.0, `frontend` — 0.15.0.

### Added

- `shared` — 0.14.0 (`glofas.py`, `stations.json`, `stations.py`): added `GloFASClient` for batched 14-day river discharge ensemble forecasts (`p25`/`median`/`p75`, `ensemble_iqr_ratio`, `daily_series`) calibrated against 1984–2025 empirical `p50`/`p90`/`p95`/`p99` thresholds for all 8 Cambodian MRC stations.
- `shared` — 0.14.0 (`weather.py`, `config.py`): extended `OpenMeteoClient` to 10-day precipitation + deep soil moisture (`7–28 cm`) + `daily_forecast`, and added `OpenMeteoEnsembleClient` (WeatherNext 3, ECMWF IFS, GFS) for ensemble spread and model agreement.
- `shared` — 0.14.0 (`confidence.py`, `models.py`): added 6-factor weighted 0–100 `ConfidenceBreakdown` (`telemetry_quality`, `spatial_proximity`, `hydro_ensemble`, `weather_ensemble`, `cross_source_agreement`, `empirical_calibration`), `day_horizon_confidence()` decay, `DailyWeatherPoint`, `DailyForecastPoint`, and additive forecast/confidence fields on `WeatherSnapshot`, `FloodForecast`, `CommuneRisk`, `AssessmentResult`, and `EvidencePayload`.
- `shared` — 0.14.0 (`agronomy.py`, `adk_tools.py`): added proactive 3–7 day `MULTIDAY_FLOOD_PREPARATION` guidance and exposed `confidence_score`, `confidence_level`, `forecast_tier`, `forecast_lead_days`, and `forecast_horizon_days` in advisor tools (`get_commune_evidence`, `evaluate_crop_directive`, `get_commune_risk`).
- `backend` — 0.9.0 (`routers/telemetry.py`): extended `GET /api/v1/telemetry/hydrograph/{station_id}` with `forecast` (anchored via damped log discharge ratio to latest gauge level with P25–P75 bounds) and `forecast_sources`.
- `frontend` — 0.15.0 (`HydrographChart.tsx`, `EvidencePanel.tsx`, `RiskList.tsx`, `AssessmentDialog.tsx`, `page.tsx`, `commune/page.tsx`, `en.json`, `km.json`): extended hydrographs across a "Now" divider with dashed forecast curves, P25–P75 shaded bands, and unified observed/forecast tooltips; added numeric confidence scores, active data-source pills, weighted confidence factor breakdowns, and 7–10 day outlook strips with 1:1 EN/KH i18n parity.

### Changed

- `shared` — 0.14.0 (`flood_hub.py`, `risk.py`, `evidence.py`, `pipeline.py`, `bulletin.py`, `digest.py`): fixed Google Flood Hub v1 schema parsing (`forecastTimeRange`, `SEVERE`/`EXTREME`, `quality_verified`, `inundationMapSet`) and added `fuse_flood_forecasts()`; added 7-day rainfall + saturated-catchment thresholds, damped Manning level projection, and 7–14 day `daily_outlook` generation; fixed `build_evidence()` parity with `sync()`/`assess_commune()` and added `glofas_coherence`, `ensemble_agreement`, and `flood_hub_agreement` cross-checks; updated bulletins and daily digests with 7-day forecast badges and confidence scores.
- `shared` — 0.14.0 (`postgres_repo.py`, `firestore_repo.py`, `verification.py`): persisted new `WeatherSnapshot` (`forecast_meta JSONB`) and `CommuneRisk` forecast/confidence fields across PostgreSQL, Firestore, and in-memory adapters with backward-compatible NULL/legacy reads, and extended `BigQueryExporter.export_weather()` with 10-day rain and ensemble spread/agreement columns.
- `bot` — 0.8.0 (`service.py`): surfaced multi-day `forecast_tier`/`forecast_lead_days` and numeric `confidence_score` in `_risk_card()`.

## [0.20.1] — 2026-11-29

Added explicit loading, completion, and error feedback states to the dashboard Refresh button and wired manual refreshes to re-fetch hydrograph readings and recent alerts alongside live stations and commune risks. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.13.1, `backend` — 0.8.0, `bot` — 0.7.0, `frontend` — 0.14.1.

### Fixed

- `frontend` — 0.14.1 (`page.tsx`, `AlertLog.tsx`, `globals.css`, `en.json`, `km.json`): added `idle` → `refreshing` → `done` / `error` Refresh button state transitions with `disabled`, `aria-busy`, spinning `<RefreshIcon />` (reduced-motion safe), concurrent-click guard, polite `aria-live` status announcements, and full refresh propagation to the selected station hydrograph and `AlertLog`.

## [0.20.0] — 2026-11-28

Migrated the interactive flood basin map from Leaflet to the Google Maps JavaScript API while keeping the Byte Lab ("river lab") theme, Cambodia national outline, point-in-polygon commune filtering, canvas-rendered commune layer, and 8 interactive MRC river station diamonds. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.13.1, `backend` — 0.8.0, `bot` — 0.7.0, `frontend` — 0.14.0.

### Changed

- `frontend` — 0.14.0 (`BasinMap.tsx`, `basin-map.css`, `google-maps.ts`, `package.json`): replaced `leaflet` / `@types/leaflet` with `@googlemaps/js-api-loader` and `@types/google.maps`; added a `google.maps.OverlayView` canvas layer for all 1,600+ communes and the Cambodia national outline plus focusable station diamond buttons in `overlayMouseTarget`; mapped the Light, Streets, and Terrain switcher options to a custom Byte Lab light roadmap style, standard Google Roadmap, and Google Terrain; added `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` build/env wiring (`.env.example`, `Dockerfile`, `deploy_web_firebase.sh`) and bilingual missing-key/load-error fallbacks (`en.json`, `km.json`).

## [0.19.2] — 2026-11-26

Basin map now draws Cambodia's national outline, frames the country instead of the commune point cloud, and hard-filters plotted communes through a point-in-polygon test, so markers can no longer read as spilling across the Vietnam border. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.13.1, `backend` — 0.8.0, `bot` — 0.7.0, `frontend` — 0.13.2.

### Fixed

- `frontend` — 0.13.2 (`BasinMap.tsx`, `geo.ts`, `cambodia-outline.json`, `build_map_outline.py`): added a national boundary polyline in a dedicated `cambodiaOutline` pane (z-index 450, above the canvas markers), replaced the point-cloud `fitBounds` with a country-extent fit (`padding: [24, 24]`, `maxZoom: 8`), added `maxBounds` clamping, and gated the plotted rows on `pointInRings` so a bad coordinate cannot render outside Cambodia.
- `frontend` — 0.13.2 (`build_map_outline.py`): new deterministic generator that unions the 1,633 MEF/OCHA ADM3 polygons, simplifies to 0.005°, drops islets, and emits a 7-ring / 820-point outline (15,697 bytes).

## [0.19.1] — 2026-11-26

Restored the Byte Lab ("river lab") navy/sky/mist color theme, `IBM Plex Sans` typography, and wave `BrandMark` while keeping the simplified 3-zone layout, Khmer typography fixes, native `<dialog>` and `<details>` disclosures, and plain-language copy. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.13.1, `backend` — 0.8.0, `bot` — 0.7.0, `frontend` — 0.13.1.

### Changed

- `frontend` — 0.13.1 (`layout.tsx`, `icons.tsx`, `globals.css`, `basin-map.css`): restored `IBM_Plex_Sans` (`--font-plex`), `#eef2f7` theme color, the navy wave `BrandMark` (`size={38}`, `rx="11"`), Byte Lab `:root` palette (`--navy: #213a63`, `--sky: #0ea5e9`, `--mist: #eef2f7`, `--ink: #0f172a`, `--slate: #526079`), `.hero-band` blueprint grid, and deep-navy `.voice-card` gradient while preserving `html[lang="km"]` `Kantumruy_Pro` legibility rules and all revamped layout/accessibility improvements.

## [0.19.0] — 2026-11-25

Mekong River Almanac UI revamp: decluttered dashboard, plain-language Khmer & English copy, unified navigation, native `<dialog>` and `<details>` disclosures, and Khmer typography fixes. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.13.1, `backend` — 0.8.0, `bot` — 0.7.0, `frontend` — 0.13.0.

### Changed

- `frontend` — 0.13.0: redesigned Dashboard, Commune Detail, and Assistant pages around the "Mekong River Almanac" civic river-teal design system (`Plus Jakarta Sans` + `Kantumruy Pro` with `letter-spacing: 0` on Khmer text + `IBM Plex Mono` for tabular readings).
- `frontend` — 0.13.0: consolidated Dashboard from 17 cards and 4 tables into 3 calm zones — Hero status with instant search, GPS lookup, and clickable risk-tier filters; 60/40 interactive `BasinMap` + `Areas to watch` commune list; unified `River levels` station strip + 7-day `HydrographChart`; and collapsible native `<details>` disclosures for `AlertLog` and printable `StatusSummary`.
- `frontend` — 0.13.0: upgraded `AssessmentDialog` to native `<dialog>` with `showModal()`, `closedby="any"` + Safari pointer-bounds light-dismiss fallback, `overscroll-behavior: contain`, and collapsible verification/reports panels; replaced hardcoded `VoicePlayer` scrubber ID with `useId()`; unified `LanguageSwitcher` to preserve `?code=` and `?stage=` across all routes; added Khmer/CJK IME-safe Enter submit guard in `AssistantChat`; moved officer sign-in behind a header disclosure so everyday visitors can chat immediately; rewrote `en.json` and `km.json` in 1:1 sync with plain-language copy.

## [0.18.1] — 2026-11-25

Live MRC telemetry calibration, gauge roster cleanup, and patrol concurrency hardening. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.13.1, `backend` — 0.8.0, `bot` — 0.7.0, `frontend` — 0.12.1.

### Fixed

- `shared` — 0.13.1 (`mrc.py`): replaced `alarm_stage_m - 10.0` QC floor with physical lower bound `QC_RANGE_MIN_M = -2.0` so legitimate dry-season Mekong levels (e.g. Kratie `8.794 m`, Kompong Cham `3.997 m`) are not rejected as `QC_OUT_OF_RANGE`.
- `shared` — 0.13.1 (`mrc.py`, `pipeline.py`): added optional `fallback_alarm_stage_m` / `fallback_flood_stage_m` fallback in `MRCTelemetryClient.fetch_station()` when live MRC JSON omits `alarmStage`/`floodStage` (e.g. Kampong Luong `020106`).
- `data` & `frontend` — 0.12.1 (`stations.json`, `commune_gazetteer_2025.json`, `BasinMap.tsx`): removed dead MRC gauge `020101` (Phnom Penh Port, `NODATA`, 1.8 km from live Chaktomuk `033401`), keeping the 8 live Cambodian MRC gauges and regenerating commune station assignments.
- `shared` — 0.13.1 (`sentinel.py`): bounded parallel dispatch (`asyncio.Semaphore(5)`) and capped audio pre-warming to the top 3 highest-severity communes (`MAX_PREWARM_COMMUNES = 3`) so `/api/v1/patrol/run` completes well under the 180s cron timeout.

## [0.18.0] — 2026-11-25

Production hardening across persistence, durable queues, officer identity, multi-day forecasting, pre-classification sensor QC, PWA offline resilience, observability, and calibration analytics. Per SemVer 0.x (rule 4), pre-1.0.0 releases may introduce breaking changes.

Package versions: `shared` — 0.13.0, `backend` — 0.8.0, `bot` — 0.7.0, `frontend` — 0.12.0.

### Added

- `shared` — 0.13.0: `StateStore` (`InMemoryStateStore` + optional `RedisStateStore`) for shared rate limits, model cooldowns, and caches; Google Flood Hub multi-day forecast client (`forecast_tier`, `forecast_lead_days`); expanded 9-station Cambodian MRC gauge roster (`stations.json` + regenerated `commune_gazetteer_2025.json`); committed `projects/firestore.indexes.json` composite indexes; `CropType` (`RICE`, `VEGETABLES`, `LIVESTOCK`) and `planting_date` auto-advance; `CommuneCalibration` & `VerificationSummary` ground-truth calibration loop; Cloud CDN immutable audio URL support (`AUDIO_CDN_BASE_URL`).
- `backend` — 0.8.0: durable Cloud Tasks enqueueing for automatic watch runs and rate-limited Telegram fan-out; Firebase ID token verification for per-officer identity alongside passcode sessions; Cloud Scheduler OIDC verification; OpenTelemetry / Cloud Trace instrumentation; rate limiting on `/communes/*/reports` and `/advisor/*`; weekly `/api/v1/digest/stage-advance` and calibration endpoints.
- `bot` — 0.7.0: multi-crop subscription profiles (`RICE`, `VEGETABLES`, `LIVESTOCK`), optional planting date with automatic stage-advance confirmation prompts, and fuzzy commune-name lookup for `/watch <commune name>`.
- `frontend` — 0.12.0: PWA manifest (`public/manifest.webmanifest`) and service worker (`public/sw.js`) caching the app shell, commune risk/evidence/assess responses, and spoken Khmer MP3 bulletins for offline rural playback; live offline/cached banner (`OfflineBanner`) in Khmer and English; optional Firebase officer email/password sign-in alongside passcode login; officer `approved_by` identity display on watch runs; observed `rain_mm` bars on `HydrographChart`; all 9 Cambodian MRC gauges on `BasinMap`; multi-day Flood Hub forecast badges.
- `infra` & `analytics`: Cloud Armor WAF and per-IP rate-limiting policy (`projects/infra/cloud_armor_policy.yaml`), Cloud Monitoring log-based metrics, alert policies, and SLO dashboard (`projects/infra/monitoring/`), plus BigQuery schema, BigQuery ML threshold calibration query, and Google Earth Engine Sentinel-1 SAR verification script (`projects/analytics/`).

### Changed

- `projects/scripts/deploy_gcp.sh`: gated unused `bot` image build behind `BUILD_BOT_IMAGE=0`, added `--no-cpu-throttling`, Cloud Tasks queue provisioning (`mekongpulse-watch`, `mekongpulse-telegram-fanout`), Firestore index deployment, OIDC Cloud Scheduler authentication (`USE_OIDC_SCHEDULER=1`), daily 07:00 digest and weekly Monday 08:00 stage-advance scheduler jobs, Vertex AI Workload Identity default (`USE_VERTEX_AI=true`), optional Cloud SQL + PostGIS (`USE_CLOUD_SQL=1`), `REDIS_URL`, `AUDIO_CDN_BASE_URL`, `ENABLE_CLOUD_TRACE`, and wired `OFFICER_PASSCODE`, `OFFICER_TELEGRAM_IDS`, and `WEB_BASE_URL`.
- `projects/frontend/firebase.json`: added `Cache-Control: no-cache` and `Service-Worker-Allowed: /` for `/sw.js` and manifest headers for `/manifest.webmanifest`.

### Fixed

- `BUG-01` (`firestore_repo.py`): populated `lat`, `lng`, and `station_level_m` in Firestore `risk_map()` and `get_commune_risk()` so the basin map renders all positioned communes in production.
- `BUG-02` (`models.py` / `firestore_repo.py`): typed `PatrolRun.id`, `SentinelAlert.id`, and `SentinelAlert.patrol_run_id` as `int | str | None` so Firestore string document IDs no longer break alert reads and debouncing.
- `BUG-03` (`sentinel.py`): 6-hour per-commune debounce now bypasses suppression on strict severity escalations (`WARNING` → `DANGER`).
- `BUG-04` (`routers/watch.py` / repositories): atomic `PENDING_APPROVAL` → `PUBLISHING` claim prevents concurrent double-posts to Telegram.
- `BUG-06` (`routers/patrol.py` / `deploy_gcp.sh`): offloaded automatic watch runs to Cloud Tasks and enabled `--no-cpu-throttling` on Cloud Run.
- `BUG-07` (`firestore_repo.py` / `firestore.indexes.json`): added composite indexes and pushed `order_by` + `limit` into Firestore queries.
- `BUG-08` (`firestore_repo.py`): fixed inverted `last_sync_age_minutes()` calculation and zero-second falsy bug.
- `BUG-09` (`bot/service.py`): `/watch <commune name>` now resolves commune names via gazetteer search.
- `BUG-10` (`mrc.py` / `risk.py`): moved range/spike sensor QC ahead of risk classification and smoothed `rate_of_rise_m_per_hr` to prevent single-tick false `WARNING` spikes.
- `BUG-11` (`bulletin.py`): routed Khmer bulletin polishing through `ModelRotator` fallback chains.
- `BUG-12` (`models.py` / repositories / `HydrographChart.tsx`): persisted observed MRC `rain_mm` and rendered rainfall bars on the 7-day hydrograph.
- `BUG-13` (`deploy_gcp.sh`): removed default unused `bot` build, scheduled daily digest, and wired officer/web environment variables.

### Security

- `BUG-05` & `IMP-03`: locked `/api/v1/subscriptions` to admin/bot callers, rate-limited public field-report and advisor endpoints, added Cloud Armor edge WAF rules, and migrated Cloud Scheduler jobs to short-lived OIDC tokens.

## [0.17.1] — 2026-11-24

Removed unused blue-green/Caddy deployment scaffolding and switched `labyrinth` to git-tracked single-container deployment. No package versions changed.

### Removed

- `.github/workflows/deploy.yml`, `projects/caddy/Caddyfile`, and `projects/scripts/deploy_blue_green.sh`.

### Changed

- `projects/docker-compose.server.yml`: restored the single-container stack (`db`, `backend` on `127.0.0.1:8080:8080`, `bot` under `--profile bot`).
- `projects/docker-compose.vertex.yml`: updated header comments for the single-container stack while keeping the read-only `/secrets` mounts on `backend` and `bot`.
- `.gitignore`: added `secrets/` and `cron.log` so server checkouts stay clean.
- `README.md` & `technical-report.md`: documented git-tracked single-container deployment on `labyrinth` (`docker-compose.server.yml` + `docker-compose.vertex.yml`), refreshed test counts (156 shared / 44 bot / 90 backend), and removed stale blue-green references.

## [0.17.0] — 2026-10-19

Officers can force-regenerate a commune briefing; the watch inbox separates actions from runs.

### Added

- `shared` — 0.12.0: `assess_commune(..., force_audio=True)` bypasses both the polished-text cache and the TTS cache, rewrites the content-addressed MP3, and local audio URLs now carry `?v=<mtime>` so browsers fetch the new file instead of replaying the old one.
- `backend` — 0.7.0: `POST /api/v1/communes/{code}/assess` accepts `force` and requires an officer session (403 `officer-auth-required` otherwise).
- `frontend` — 0.11.0: an officer-only **Regenerate briefing** button on the commune page when the assistant session is present. The watch inbox now has a distinct **Start a watch** action panel and a **Recent runs** list separated by a rule; pending runs are listed first with a status stripe.
- `bot` — 0.6.2: strips the audio `?v` query when fetching local audio for Telegram voice notes.

### Changed

- `technical-report.md` 1.13.1 → 1.14.0 and `product-report.md` 1.7.3 → 1.8.0 — force regeneration, versioned audio, and the redesigned inbox documented. Tests: 156 shared / 90 backend / 44 bot.

## [0.16.1] — 2026-10-19

Voice input rejects silence and tiny clips instead of hallucinating a transcript.

### Fixed

- `frontend` — 0.10.1: microphone capture now uses echo cancellation, noise suppression, and auto gain; a live input-level bar shows whether the mic is hearing anything. Recordings shorter than 1.2 s, with no signal, or under 2.5 KB are rejected with a clear “too short / no speech captured” message before transcription.
- `backend` — 0.6.1: `POST /api/v1/advisor/transcribe` normalizes MIME (`audio/webm;codecs=opus` → `audio/webm`) and rejects decoded clips under 1.5 KB with HTTP 422 `audio-too-short`, so Opus silence/DTX never reaches the model. The live request that produced a meaningless 47-character transcript was 1,192 bytes.

### Changed

- `technical-report.md` 1.13.0 → 1.13.1 and `product-report.md` 1.7.2 → 1.7.3 — voice capture safeguards documented; backend tests now 89.

## [0.16.0] — 2026-10-19

The officer page separates chat from watch approvals; Telegram stops blocking on long turns.

### Added

- `frontend` — 0.10.0: **Assistant / Watch inbox** tabs on the officer page, with a pending-approval badge. Both views stay mounted so the chat draft and watch state are preserved; only one is visible.

### Fixed

- `bot` — 0.6.1: `concurrent_updates(8)` so a long advisor, TTS, or watch turn no longer blocks later messages; the typing action is refreshed every 4 seconds; free-text questions and `/watch <commune>` show an immediate Thinking/Running bubble that is edited into the answer; watch approvals are serialized so a double tap cannot publish twice.

### Changed

- `technical-report.md` 1.12.0 → 1.13.0 and `product-report.md` 1.7.1 → 1.7.2 — tabbed officer views and Telegram responsiveness documented.

## [0.15.0] — 2026-10-18

Telegram usability: a command menu and a one-tap watch picker.

### Added

- `bot` — 0.6.0: registers the Telegram command menu at startup (`/start`, `/watch`, `/risk`, `/report`, `/mysubs`, `/subscribe`, `/digest`, `/help`). `/watch` with no arguments now lists the five highest-risk communes as inline buttons, plus a refresh action; picking one runs the watch and returns the approve/reject draft. `/watch <name or code>` still works for a specific commune.

### Changed

- `technical-report.md` 1.11.0 → 1.12.0 and `product-report.md` 1.7.0 → 1.7.1 — Telegram menu/picker documented; bot tests now 44.

## [0.14.0] — 2026-10-18

Autonomous watch-officer runs with human approval.

### Added

- `shared` — 0.11.0: `AgentRun` (stored in `agent_runs`) plus `run_watch()`, which gathers evidence, builds the deterministic bilingual draft, records the agent rationale/tool trace, and stores a pending approval task. A provider outage still leaves the deterministic draft reviewable.
- `backend` — 0.6.0: `GET/POST /api/v1/watch/runs` and `POST /api/v1/watch/runs/{id}/approve|reject` (officer auth). Approval publishes through the same Telegram channel publisher; rejection closes the task. Patrol queues up to `WATCH_AUTO_MAX_RUNS` runs for upward WARNING/DANGER transitions.
- `frontend` — 0.9.0: watch inbox on the assistant page — run a watch on the focused (or highest-risk) commune, review the tool trace and draft, edit, approve/publish, or reject; polls every 30 seconds.
- `bot` — 0.5.0: `/watch <commune>` returns the draft with inline approve/reject buttons for chat IDs in `OFFICER_TELEGRAM_IDS`; without the allowlist, Telegram approval stays disabled.

### Changed

- `technical-report.md` 1.10.0 → 1.11.0 and `product-report.md` 1.6.1 → 1.7.0 — watch-officer workflow documented; tests now 155 shared / 87 backend / 41 bot.

## [0.13.0] — 2026-10-18

Shared links keep their voice note instead of regenerating it on every view.

### Fixed

- Voice-cache churn: the audio signature now buckets river level to 0.1 m, 48-hour rain to 5 mm, and rate to the bulletin's fast/slow/stable wording; score and exact rate are no longer part of the key. A 15-minute telemetry tick reuses the MP3, while a tier, reason, directive, lead-time, or meaningful level change still regenerates it. Cache namespace bumped to `v3`.
- Commune share links now carry the selected crop stage (`?stage=`), and selecting a stage updates the URL, so recipients request the same briefing and hit the same cached audio.

### Changed

- `shared` — 0.10.0; `frontend` — 0.8.0; `technical-report.md` 1.10.0; `product-report.md` 1.6.1.

## [0.12.1] — 2026-10-18

Voice bulletins use the cheaper, lower-latency Flash-Lite TTS model.

### Changed

- `shared` — 0.9.1: default `GEMINI_TTS_MODEL` is `gemini-3.8-flash-lite-tts` ($6/M audio output vs $9/M on Flash TTS, and built for low-latency synthesis). The audio cache namespace is bumped to `v2`, so clips synthesized with Flash TTS are not reused.
- `technical-report.md` 1.9.0 → 1.9.1 — TTS model and cache namespace updated; ADR-0005 amended.

## [0.12.0] — 2026-10-18

Runtime switched to Vertex AI so the deployment bills through Google Cloud instead of a depleted Gemini prepay balance.

### Added

- Vertex AI mode across bulletin polish, TTS, STT, and the advisor (`USE_VERTEX_AI`, `VERTEX_PROJECT`, `VERTEX_LOCATION`); a read-only service-account key at `/secrets/vertex-sa.json` is supplied by `docker-compose.vertex.yml`, kept outside the repository with mode 600.
- `ADVISOR_USE_ADK` (default `true`). ADK's `GoogleLLM` stalls indefinitely on Vertex AI in the current SDK, so the deployment sets it to `false` and uses the equivalent native ReAct loop, which works with Vertex and still records tool calls. The loop now replays the model's original parts (including Gemini 3 `thought_signature`) before tool responses; Vertex rejects reconstructed function calls otherwise.

### Changed

- `shared` — 0.9.0: engine selection is explicit; the advisor error now names both Gemini API and Vertex configuration.
- `technical-report.md` 1.8.0 → 1.9.0 — Vertex deployment, credentials, and the ADK workaround documented.

## [0.11.0] — 2026-10-18

Sync work is halved and repeat commune views stop re-billing Gemini quota.

### Added

- `scripts/benchmark_api.py` and `scripts/benchmark_server.py` measure API latency/size, sync wall time, per-table row deltas, host and database footprint; `BENCHMARKS.md` records the measured numbers and reproduction commands.
- `shared` — 0.8.0: weather forecasts are cached for `WEATHER_REFRESH_MINUTES` (default 60) since Open-Meteo updates hourly; polished Khmer bulletins are cached in-process by template digest (512 entries); commune-risk rows are written only when tier/score/reason/lead time/drivers/station/estimate actually change.

### Changed

- `scripts/server_sync.sh` and `scripts/deploy_gcp.sh` trigger `/patrol/run` only. Patrol performs a full `pipeline.sync()` first, so the extra `/telemetry/sync` call duplicated every ingest and risk write (192 → 96 syncs/day; ~296k → ~148k risk row writes/day before diffing).
- `technical-report.md` 1.7.1 → 1.8.0 — cost controls and benchmark references updated.

## [0.10.0] — 2026-10-18

Spoken bulletins are cached and reused instead of regenerated on every commune view.

### Fixed

- `shared` — 0.7.0: spoken bulletins are now content-addressed. `_synthesize_audio` hashes the deterministic briefing inputs (commune, crop stage, risk tier/score/reason, station levels, rain, directives) and keys the MP3 as `{commune}/v1-{digest}.mp3`; it probes the store with the new `head()` method and returns the existing file when the situation is unchanged. TTS runs only when the briefing actually changes, so repeated commune clicks reuse audio and a changed reading still produces a fresh bulletin. `AudioStoreProtocol` gains `head()`, implemented for the local disk and GCS stores.

### Changed

- `technical-report.md` 1.7.0 → 1.7.1 — audio cache behavior documented.

## [0.9.0] — 2026-10-18

Assistant replies render as markdown, the officer thread survives refresh, and channel-post failures explain themselves.

### Added

- `frontend` — 0.7.0: assistant replies render through `react-markdown` + `remark-gfm` — headings, bold/italic, lists, tables, code, blockquotes, and safe external links, with no raw HTML — styled at chat scale for Khmer text. The conversation and focused commune now persist in `localStorage` (60-message cap, defensive validation, storage failures degrade silently) with a clear-conversation control. 342 message keys per locale.
- `backend` — 0.5.0: admin `GET /api/v1/telegram/channel` verifies that the bot can see the configured broadcast channel and returns its id/type/title/username, or `ok: false` with actionable setup guidance. Publish and digest failures now map Telegram errors (`chat not found`, missing rights, blocked/kicked, timeout/network) to operator instructions instead of raw error text; the digest reports publisher errors as `status: error` rather than claiming success.

### Changed

- `technical-report.md` 1.6.0 → 1.7.0 — markdown rendering, client-side thread persistence, and the channel diagnostic endpoint documented; test counts refreshed (146 shared, 83 backend, 37 bot).
- `product-report.md` 1.5.0 → 1.6.0 — assistant formatting/history and channel-setup guidance reflected in FR-13.

## [0.8.0] — 2026-10-18

The advisor survives one model's daily quota by rotating to sibling Gemini Flash models at the call level.

### Added

- `shared` — 0.6.0: `model_rotation.py` — an ordered chain from `GEMINI_TEXT_MODEL` plus `GEMINI_FALLBACK_MODELS` (default `gemini-3.7-flash,gemini-3.6-flash,gemini-3.5-flash-lite`) with in-process cooldowns: quota 429 for one hour, overload 503 for one minute, missing model 404 for six hours. Both engines rotate per model call — an ADK `BaseLlm` wrapper and the native google-genai ReAct caller — and STT follows the same chain, so a failed turn is never replayed and `publish_to_channel` cannot post twice. A failure after partial output is raised, not retried.

### Changed

- `technical-report.md` 1.5.0 → 1.6.0 — model fallback documented in the architecture and security notes; ADR-0011 records why rotation happens per call and why Gemma was rejected. Verified against the live key: `gemini-3.7-flash`, `gemini-3.6-flash`, and `gemini-3.5-flash-lite` each return tool calls; `gemma-4-26b-a4b-it` emits a correct function call but leaks its reasoning and ignored the Khmer instruction in the final answer, while `gemma-4-31b-it` returns 500 with tools.
- Test counts refreshed: 146 shared, 73 backend, 37 bot.

## [0.7.0] — 2026-10-18

The officer assistant becomes a first-class page with passcode sign-in and Khmer voice input — no more pasting the admin token.

### Added

- `shared` — 0.5.0: `stt.py` — `transcribe_audio(settings, audio, mime_type, locale_hint)` sends a recorded clip to `gemini-3.8-flash` audio understanding and returns the transcript; no key, provider failure, or an empty result raises `TranscriptionUnavailable` instead of leaking a 500. Config gains `OFFICER_PASSCODE` (falls back to `ADMIN_TOKEN`) and `OFFICER_SESSION_TTL_HOURS` (default 12).
- `backend` — 0.4.0: `POST /api/v1/officer/login` exchanges the officer passcode for an HMAC-SHA256-signed, expiring session (`v1.<exp>.<sig>`); wrong passcode 401, sign-in unconfigured 503, five failed attempts per IP per minute 429, all comparisons constant-time. `POST /api/v1/advisor/transcribe` (`{audio_base64, mime_type, locale_hint}` → `{text}`; 413 above 4 MB decoded, 503 when transcription is unavailable). The advisor authorizes publishing with `Authorization: Bearer <session>`; the legacy `X-Officer-Token` admin header remains for scripts.
- `frontend` — 0.6.0: dedicated assistant page `/{locale}/assistant` — full-page chat with a focus-commune chip, collapsible tool trace, and action statuses, linked from the header nav, the bottom nav, and a dashboard CTA card. Sign-in card replaces the raw token field: passcode → stored session with client-side expiry and sign-out. Khmer-capable voice input (MediaRecorder → server STT, 60 s cap, permission/size/unavailable handling, cancel discards without a request). 340 message keys per locale.

### Changed

- `frontend` — the sidebar officer panel is gone; the assistant now has its own surface instead of sitting at the edge of the dashboard.
- `docs` — product and technical reports 1.5.0: FR-13 and AC-11 cover session sign-in, new AC-14 covers spoken Khmer input; the security section documents the session bearer token and the retained script header; ADR-0010 records the passcode → session and server-side STT decisions; test counts refreshed (135 shared, 73 backend, 37 bot).

## [0.6.1] — 2026-10-18

The advisor degrades gracefully when the LLM provider fails (Gemini free-tier 429 exhausted).

### Fixed

- `shared` — 0.4.1: `answer()` / `answer_detailed()` classify provider failures (`google.genai` ClientError/ServerError, ADK's resource-exhausted wrapper) and raise `AdvisorUnavailable` instead of leaking the raw exception. `POST /api/v1/advisor` now returns the designed 503 problem instead of a 500, and the Telegram advisor keeps its friendly fallback text. Found while live-verifying the new endpoint with the free-tier quota exhausted.

## [0.6.0] — 2026-10-18

Verification and ground truth: a deterministic evidence layer, field reports, an officer assistant with real channel actions, a bilingual daily digest, and a Khmer-first bilingual web with a public commune page.

### Added

- `shared` — 0.4.0: `evidence.py` — deterministic QC over the stored station series (gaps, stuck values, spikes, range), heuristic cross-checks (rainfall agreement, upstream coherence), a confidence label with stable reason ids, a 5-step bilingual evidence chain, and the MRC-style limitations notice; no LLM in any verdict. `digest.py` — `build_digest(repo, settings) -> (khmer, english)` from persisted risk rows only.
- `shared` — three officer tools in `adk_tools.py`: `get_commune_evidence`, `draft_status_update` (deterministic bilingual text from stored rows), and `publish_to_channel` (a real post to the public channel, gated by the officer token, statuses `denied`/`unavailable`/`posted`/`error`); tool-call tracing via `answer_detailed` → `AdvisorOutcome` with the recorded calls. `FieldReport` model + `field_reports` table with idempotent DDL and `add_field_report`/`list_field_reports` across the memory, PostgreSQL, and Firestore repositories; `WEB_BASE_URL` setting (defaults to the Firebase console) for commune-page links.
- `backend` — 0.3.0: `GET /api/v1/communes/{code}/evidence` (provenance payload; 404/409 problems); `POST /api/v1/communes/{code}/reports` (201, source "web") and `GET .../reports` (limit 1..100); `POST /api/v1/advisor` returning `{reply, tool_calls, actions}`, with publishing driven by the `X-Officer-Token` header (the admin token); admin-guarded `POST /api/v1/digest/send` posting the bilingual digest to the public channel.
- `bot` — 0.4.0: `/report` flow — pick a subscribed commune, answer `water_reached`/`no_water`/`other` with buttons, reporter label recorded, source "telegram"; `/digest` returns the bilingual digest in DM; escalation posts now append the commune-page link (`{WEB_BASE_URL}/km/commune?code=...`).
- `frontend` — 0.5.0: next-intl 3.26.5 with Khmer-default `[locale]` routing (English toggle) across the console, static export with `trailingSlash` and the Firebase `/` rewrite to `/km/index.html`; new public commune page `/{locale}/commune?code=XXXXXX` (one-tap Listen with a text fallback when audio is null, crop-stage chips, evidence summary, field reports, share); `AssessmentDialog` shows the evidence panel, field reports and a link to the full page; officer assistant panel (chat UI, collapsible tool trace, channel-post status, token kept in localStorage); 316 message keys per locale.
- `scripts` — `server_digest.sh`: daily 07:00 (Asia/Phnom_Penh) cron trigger for the digest, mirroring `server_sync.sh` and its admin bearer-token pattern.
- `docs` — product and technical reports 1.4.0: FR-11..15 and AC-09..13; relay-mediated farmer reach with `research/farmer-reach.md`; ADR-0007 (Telegram as relay/broadcast surface, supersedes ADR-0003), ADR-0008 (deterministic verification layer), ADR-0009 (next-intl Khmer-first); new API paths and schemas, the `field_reports` ERD entry, and refreshed test counts (126 shared, 45 backend, 37 bot).

### Changed

- `product-report.md` 1.3.0 → 1.4.0 — farmers are reached through relay people and Telegram is repositioned as a broadcast/relay surface; extension advisors enter as persona PER-004; officials' console and officer assistant serve PER-001/PER-004; Tier 3 adds photo-attached reports and Facebook posting and labels existing roadmap items with their `research/features-scan.md` ranks.
- `technical-report.md` 1.3.0 → 1.4.0 — architecture, API spec, ERD, ADRs, and traceability matrix brought level with the shipped stack; `WEB_BASE_URL` and the self-hosted digest cron documented.
- `README.md` — test counts refreshed (126 shared, 37 bot, 45 backend) and the self-hosted schedule notes the daily digest cron and `WEB_BASE_URL`.

## [0.5.0] — 2026-10-18

Blue-green deployment for the self-hosted `labyrinth.ts` stack, driven by a GitHub Actions pipeline that runs on every PR and merge. No package versions changed — this release is deployment infrastructure and docs only.

### Added

- `ci` — `.github/workflows/deploy.yml`: a PR to `main` builds the dashboard into a `pr-<n>` Firebase preview channel (URL commented on the PR) and rebuilds the API preview slot; a merge builds the idle API color, switches traffic to it, then builds the dashboard from main, deploys it to the channel named after the new color and promotes that channel to live. `workflow_dispatch` runs the same pipeline or a `rollback` (color flip, no rebuild). Fork PRs are skipped — they get no secrets. Two CLI facts the pipeline encodes: firebase-tools 15 has no `hosting:channel:release`, so promoting is `hosting:clone <site>:<color> <site>:live`; and channels default to a 7-day TTL, so both the PR channel (14d) and the color channels (30d, refreshed every merge) set one.
- `scripts` — `deploy_blue_green.sh`: build the idle color → health-check it on its loopback port (`/api/v1/health`) → rewrite the Caddyfile → `caddy reload`. Flags `--preview` (PR slot only), `--switch-only` (flip back, no rebuild) and `--status`; `flock` serializes concurrent deploys, a failed health check leaves the live color untouched and dumps the failed container's log tail.
- `deploy` — `caddy/Caddyfile`: the proxy the Cloudflare tunnel already targets (`http://localhost:8080`). Both API colors are upstreams with `lb_policy first` (active color listed first) and active health checks, so a dead active color fails over to the other one without a redeploy.

### Changed

- `deploy` — `docker-compose.server.yml`: the single `backend` service is now `backend-blue` (`127.0.0.1:8081`), `backend-green` (`127.0.0.1:8082`) and `backend-preview` (`127.0.0.1:8083`) from one shared `x-api` anchor, with `caddy` owning `:8080`. The bot waits on `db` instead of the API: it reads the database and the public audio URL, not the API service name.
- `docs` — README §5 documents the color slots, the workflow table, the four script flags, the repository secrets, and the one-time channel seed, plus the caveat that both colors share one database (schema changes must stay backward-compatible for the color still serving).

## [0.4.2] — 2026-10-18

TTS outages degrade to text instead of failing the request.

### Fixed

- `shared` — 0.3.2: `GeminiTTS.synthesize` converts any generation failure (quota 429, safety blocks, transient API errors) into `TTSUnavailable`, which the pipeline already treats as "deliver the text bulletin without audio". A live free-tier quota exhaustion (`429 … limit: 10, model: gemini-3.8-flash-tts`) was surfacing as `500 Internal server error` on `POST /api/v1/communes/{code}/assess` instead of the documented text-only fallback.

## [0.4.1] — 2026-10-18

Voice notes no longer read the announcer instructions aloud, and the assessment dialog opens above the map.

### Fixed

- `frontend` — 0.4.1: the assessment dialog opened from the basin map rendered underneath it. The backdrop sat at `z-index: 40` while Leaflet's panes reach 700, its controls 1000, and the basemap switcher 1100, so every map layer painted over the dialog. The backdrop now stacks at `z-index: 1200`, above all map layers.
- `shared` — 0.3.1: voice notes no longer open by reading their own delivery instructions aloud. `synth_tts_prompt()` sent the multi-sentence "You are a calm, respectful announcer…" preamble plus tone rules as part of the spoken text, and a live voice note read all of it before the bulletin. The TTS model has no developer-instruction channel (routing the text through `system_instruction` returns `400 Developer instruction is not enabled for this model`), so the prompt is now a single short colon-terminated style line ("Read this aloud in Khmer with a calm, reassuring tone…") followed by the bulletin only. Regression tests pin the prompt shape and assert no `system_instruction` is sent.

## [0.4.0] — 2026-10-18

The officials' console gets its Tier 3 read-path tools: a printable status summary, CSV export, alert dispatch log, and an interactive basin map.

### Added

- `frontend` — 0.4.0: printable basin status summary (`StatusSummary`) with tier counts, a station status table, the top-10 elevated communes, and a print/PDF layout; client-side CSV export of the risk register (`lib/csv.ts`) with a UTF-8 BOM so Excel reads Khmer names correctly; alert dispatch log (`AlertLog`) reading `GET /api/v1/alerts/log` with commune names, tier, directive, recipients, bulletin details, and voice-note links; Leaflet basin map with switchable Esri Light Gray, OpenStreetMap, and OpenTopoMap basemaps, canvas-rendered commune markers, and station diamonds.
- `backend` — 0.2.0: `GET /api/v1/alerts/log` — public, newest-first log of dispatched sentinel escalations with gazetteer-enriched commune names; `limit` defaults to 50 and clamps to 1..200.
- `shared` — 0.3.0: `Repository.recent_sentinel_alerts(limit)` implemented across the memory, PostgreSQL, and Firestore adapters (newest escalation first); the Postgres row mapping is shared with `last_sentinel_alert`.

### Changed

- `frontend` — the static SVG basin map is replaced by Leaflet. The console now requests basemap tiles from Esri, OpenStreetMap, or OpenTopoMap, so the "no external map provider" claim no longer holds; the commune and station overlays still render over the neutral canvas when tiles are slow or blocked. The default Light style uses Esri Light Gray because CARTO's keyless Positron endpoint now serves watermarked "API KEY REQUIRED" tiles. The now-unused SVG projection helper (`project()`) is removed from `lib/design.ts`.
- `docs` — product and technical reports 1.3.0: FR-10 and AC-08 cover the summary, CSV export, and alert log; the API spec includes `/api/v1/alerts/log`; the map stack and map claims match Leaflet and its tile providers; README test counts refreshed to 94 shared, 28 bot, 28 backend.

### Fixed

- `shared`, `backend`, `bot` — test settings are hermetic (`_env_file=None`). Running pytest from the `projects/` root previously loaded `.env` → `.env.staging`, so a real Gemini or Telegram key turned unit tests into live network calls: flaky failures when the provider rejected them, hangs when it was slow. All three suites now pass offline from any working directory.

## [0.3.3] — 2026-10-18

Stage-personalized push alerts, a read-only console fix, and the technical report brought level with the shipped stack.

### Added

- `shared` — 0.2.0: sentinel escalations now dispatch per stored stage. Subscribers are grouped by their subscription's rice stage and each group gets its own directive set; subscribers without a stored stage keep the conservative ripening default (INV-03). Covered by `test_escalation_personalizes_by_stored_stage`.
- `docs` — `research/features-scan.md`, `research/sellers-market.md`, `research/gov-workflow.md`: comparable-systems inventory with candidate features; Cambodian paddy-market evidence (buyer information gap; the public-signal design constraint); NCDM reporting chain plus the officials' console roadmap.

### Changed

- `bot` — 0.3.0: `make_telegram_dispatcher` accepts `post_to_channel` (default `true`; existing two-argument call sites unchanged); the sentinel sets it so the public channel receives exactly one post per commune escalation, carried on the ripening group.
- `frontend` — 0.3.1: the assessment dialog no longer offers crop-stage chips. The console is read-only (FR-10), so `api.assess()` omits `crop_stage` and the backend applies its conservative ripening default; the dead `CROP_STAGES` constant and `.crop-stage-row` rule are removed.
- `docs` — `technical-report.md` 1.1.0 → 1.2.0: aligned with the shipped stack and revised product report — `gemini-3.8-flash` + `gemini-3.8-flash-tts` (24 kHz PCM → MP3 via `lameenc`), zero-tile SVG/canvas console (Google Maps and Material Web claims removed), 15-minute scheduler, four-station roster including `019802` Kompong Cham, `TEST-SPA-01` corrected to `081001` (Khpob) with new `TEST-SPA-03`, agronomy fixture rewritten against the real `AgriDecisionEngine` API, ADR-0005 amended, deployment topology (Cloud Run target + current self-hosted demo with the Firebase console) stated, FR-10 added to the traceability matrix (10/10).
- `docs` — `product-report.md`: FR-10 Officials' Coordination Console added; sellers/traders scoped as public-signal-only beneficiaries with the documented ethics constraint; non-goals 7–8 added (no buyer feeds, no parallel damage pipeline); Tier 3 roadmap rebuilt from the three new research notes.

### Fixed

- `shared`, `bot` — sentinel escalations ignored each subscriber's stored rice stage (the patrol always assessed with `RIPENING`), so the push path did not match FR-09/AC-03's stage-aware promise. Push alerts now carry each subscriber's stage's directives; the public-channel post stays single and conservative.

## [0.3.2] — 2026-10-18

Product report 1.2.0 (audience split) plus sourced research notes for the AI Builder Cup submission.

### Added

- `docs` — `research/`: sourced research for the submission. `competition.md` (Google Cloud AI Builder Cup 2026 rules, themes, rubric, submission constraints, from primary sources), `landscape.md` (flood/agri advisory landscape and the hazard × stage × Khmer gap), `cambodia-context.md` (fact-check of the report's figures against institutional sources).
- `docs` — `product-report.md` §5 "Google Cloud AI Builder Cup 2026 alignment": theme mapping, rubric mapping (40/25/25/10), submission constraints checklist.

### Changed

- `docs` — `product-report.md` 1.1.0 → 1.2.0: audience split made explicit. Farmers are served only through the Telegram bot, where the rice-stage profile is asked once and stored on the subscription (FR-04/06/09, AC-01/07, JRN-03/04); the web dashboard is specified as a read-only officials' console (non-goal 5, AC-08, JRN-08/09), so no crop-stage prompt exists outside the bot.
- `docs` — `product-report.md`: claims corrected to match the shipped stack (zero-tile SVG basin map instead of Google Maps Platform; `gemini-3.8-flash` + `gemini-3.8-flash-tts` instead of Gemini 2.0 Flash; 15-minute scheduler; MFI CSV export marked Phase 2).
- `docs` — `product-report.md`: figures fact-checked and corrected (2022: 152,386 ha affected, 85,482 households; US$405–500/ha production cost instead of $400–700/ha "fertilizer and seed"; EWS 1294 ~118,000 subscribers; station `019803` → `033402` for Koh Khel; Koh Thom and Peam Chor corrected from communes to districts; stage default noted as season-aware).

## [0.3.1] — 2026-10-18

Self-hosted API: the dashboard stays on Firebase Hosting, but the API now runs on the `labyrinth.ts` server instead of a laptop tunnel.

### Added

- `scripts` — `docker-compose.server.yml`: API + dedicated PostgreSQL sidecar for the `labyrinth.ts` host. The port is published on loopback only (the host's existing Cloudflare tunnel is the sole ingress), `restart: unless-stopped` survives reboots, and a `bot` profile runs the optional Telegram poller.
- `scripts` — `server_sync.sh`: telemetry sync + sentinel patrol trigger for cron (`*/15 * * * *`), mirroring the two Cloud Scheduler jobs in `deploy_gcp.sh`.
- `docs` — self-hosted API section in `README.md` (rsync + compose, tunnel hostname `mekongpulse-api.labyrinth.buzz`, dashboard republish, bot profile).

### Changed

- `scripts` — public API moved from the ephemeral `trycloudflare.com` quick tunnel to `https://mekongpulse-api.labyrinth.buzz` (Cloudflare Tunnel on the server); the Firebase dashboard was republished against the new URL.

## [0.3.0] — 2026-10-17

Dashboard redesign: light "river lab" theme derived from the bytelabkh.com brand tokens.

### Changed

- `frontend` — 0.3.0: full visual rebuild. The Material 3 dark theme (navy/cyan on near-black) is replaced by a light system built on the Byte Lab palette: white paper, mist `#eef2f7` bands, navy `#213a63` for primary actions, sky `#0ea5e9` as the single accent, ink/slate text, hairline borders. IBM Plex Sans + IBM Plex Mono replace Roboto; Kantumruy Pro remains the Khmer fallback.
- `frontend` — new hero band stating the basin condition in plain language ("N communes in flood danger") with a risk-distribution bar and tier legend, replacing the duplicated basin-summary card.
- `frontend` — the Khmer voice bulletin now lives in a signature deep-navy panel on the dashboard and inside the assessment dialog.
- `frontend` — station selector chips are merged with the hydrograph card; emoji tier markers and glyph placeholders are replaced with drawn icons and colored dots.

### Fixed

- `frontend` — map, hydrograph canvas, badges, and dialogs all render against the new light tokens (dark-theme color values removed).

## [0.1.3] — 2026-10-17

### Fixed

- `shared` — the Khmer bulletin polish prompt now forbids preamble/meta text and markdown. A live smoke test showed the model prefixing the bulletin with "Below is the revised message…" plus `**`/`---` formatting, and that exact text was what the TTS voice note spoke; the polished output now starts with the bulletin itself.
- `scripts` — `run_dev.sh` now loads the active `.env` preset into the environment before starting services; previously the backend/bot ran without `ADMIN_TOKEN`, `LOG_SALT`, or the bot token (defaults only), so admin routes returned 401 in dev.
- `scripts` — `deploy_gcp.sh` corrected for the API-key path and hardened before its first live run: Cloud Run now gets `USE_VERTEX_AI=false` (the stale `VERTEX_*` env would have broken the first production boot), `GCS_BUCKET` is passed to the service, and a new step 2 provisions the Firestore database plus the public-read audio bucket. Command printing now redacts secret values in both dry and real modes, and the Telegram webhook step expands the bot token (it previously sent a literal `${TELEGRAM_BOT_TOKEN}`).

### Added

- `docs` — free-tier live demo path (local API + `cloudflared` tunnel + Firebase Hosting) in `README.md`, for running without a GCP billing account.

## [0.2.1] — 2026-10-17

Voice bulletins now actually reach users — both interactive paths never requested them.

### Fixed

- `frontend` — 0.2.1: assessments now send `with_audio: true`. The dashboard never requested audio, so `assessment.audio` was always null and the voice player's controls were permanently disabled. The dialog copy now sets expectations for the ~minute TTS takes.
- `bot` — 0.2.0: `/risk`, location, and callback lookups reply with the Khmer voice bulletin, uploaded as voice bytes (Telegram's servers cannot fetch dev URLs like `http://localhost:8080`), with a typing indicator while synthesis runs.

## [0.1.2] — 2026-10-17

Security hardening: transport loggers no longer print request URLs.

### Fixed

- `shared` — `configure_logging` now keeps `httpx`/`httpcore` at WARNING. httpx logs full request URLs at INFO, and Telegram API URLs embed the bot token (`/bot<token>/getMe`), which leaked the token into service logs (and would have reached Cloud Logging in production). Found while verifying the dev boot.
- `shared` — regression test in `tests/test_logging_utils.py` asserts the transport loggers stay silenced.

## [0.2.0] — 2026-10-17

Web deployment moves to Firebase Hosting (static export); Cloud Run stays the backend runtime.

### Added

- `frontend` — `NEXT_OUTPUT=export` build mode (conditional in `next.config.mjs`; the containerized staging stack keeps `standalone`), plus `firebase.json` and `.firebaserc` targeting the `ai-builder-cup-9f8cd` Hosting site.
- `scripts` — `deploy_web_firebase.sh`: builds the export against a backend URL (`NEXT_PUBLIC_API_BASE_URL`) and deploys to Firebase Hosting; dry-run by default.
- `frontend` — `id`/`name` attributes on the commune search field, voice-note scrubber, and province filter (resolves the remaining console notice).

### Changed

- `scripts` — `deploy_gcp.sh` no longer deploys a web Cloud Run service; its step 6 now invokes the Firebase web deploy after capturing the backend URL, and CORS defaults to `https://ai-builder-cup-9f8cd.web.app`. `frontend/cloudbuild.yaml` removed.
- `repo` — environment presets (`.env.development`, `.env.staging`, `.env.production`) are no longer tracked in git; they now hold real secrets and live only on the operator's machine (`.env.*` is gitignored).
- `repo` — production Gemini runs on the API-key path (`USE_VERTEX_AI=false`): no Vertex project, no cross-project IAM. `technical-report.md` updated to match.
- `frontend` — version 0.2.0.

## [0.1.1] — 2026-10-17

Hardening pass after the first end-to-end runs against live MRC telemetry and PostgreSQL.

### Fixed

- `shared` — risk reads from PostgreSQL failed with `KeyError`: the row mapper expected `lat`/`lng`, the columns are `latitude`/`longitude`.
- `shared` — `CommuneRisk.station_level_m` was always `null` in Postgres reads; `risk_map`/`get_commune_risk` now attach the station's latest gauge reading (parity with the in-memory repository).
- `shared` — the elevation rule is now distance-gated (`WATER_SURFACE_PROXY_MAX_KM = 50`): a gauge more than 50 km away no longer fabricates DANGER for communes outside the backwater corridor (INV-01). On live data this reclassified 66 remote coastal/lake communes from DANGER to their stage-based tier; head-based lead times fall back to stage-based estimates at the same distance. Unknown distance stays conservative.
- `frontend` — `/favicon.ico` 404 (sole console error on the dashboard); added `app/icon.svg` (M3-token palette).

### Added

- `shared` — `tests/test_weather.py` covering FR-02 (48h/7d rain windows, 24h peak, soil moisture, short-forecast and HTTP-error paths).
- `shared` — distance-gate tests in `tests/test_risk.py` (near/far/unknown station distance).

### Changed

- All three Docker images delete the uv/bun download caches in the same layer (smaller images; keeps `gcloud builds submit` BuildKit-free compatible).

## [0.1.0] — 2026-10-17

Initial build: shared domain engine (FR-01..05, 07), FastAPI backend (FR-06, 09 + APIs), Telegram bot, Next.js 14 M3 dashboard, multi-environment presets (`dev`/`staging`/`production`), local Docker Compose staging stack, and the dry-run-first GCP deploy script.
