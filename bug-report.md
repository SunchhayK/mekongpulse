# MekongPulse bug report

Date: 2026-11-25
Scope: Static and behavioral audit of `projects/shared`, `projects/backend`, `projects/bot`, `projects/frontend`, and `projects/scripts/deploy_gcp.sh`.

## Summary

| ID | Severity | Component | Summary |
| :--- | :--- | :--- | :--- |
| BUG-01 | Critical | `firestore_repo.py` / `BasinMap.tsx` | Firestore `risk_map()` omits `lat`, `lng`, and `station_level_m`, leaving the basin map empty in production |
| BUG-02 | Critical | `firestore_repo.py` / `models.py` | Firestore `save_patrol_run()` stores string document IDs in `int`-typed `PatrolRun.id` and `SentinelAlert.patrol_run_id`, crashing alert reads |
| BUG-03 | High | `sentinel.py` | 6-hour per-commune debounce suppresses `WARNING` to `DANGER` escalations |
| BUG-04 | High | `routers/watch.py` | Web watch-run approval has no concurrency lock or atomic status check, allowing duplicate channel posts |
| BUG-05 | High | `routers/subscriptions.py` / `routers/communes.py` | Subscription CRUD and web field-report submission have no authentication or rate limiting |
| BUG-06 | High | `routers/patrol.py` / `deploy_gcp.sh` | FastAPI `BackgroundTasks` for automatic watch runs can be throttled or killed on Cloud Run after HTTP 200 |
| BUG-07 | High | `firestore_repo.py` | Missing Firestore composite indexes for `last_sentinel_alert()` and `recent_turns()`, plus unbounded collection scans |
| BUG-08 | Medium | `firestore_repo.py` | `last_sync_age_minutes()` computes max age (stalest station) instead of newest sync and returns `None` when age is 0 |
| BUG-09 | Medium | `bot/service.py` | Telegram `/watch <commune name>` only accepts 6-digit codes despite prompting officers to type commune names |
| BUG-10 | Medium | `mrc.py` / `risk.py` | Unfiltered two-point `rate_of_rise_m_per_hr` allows a single noisy sensor tick to trigger false `WARNING` alerts before QC runs |
| BUG-11 | Medium | `bulletin.py` | Khmer bulletin polishing bypasses `ModelRotator` and fails silently on 429/503 instead of trying fallback models |
| BUG-12 | Low | `postgres_repo.py` / `firestore_repo.py` | MRC station `rain_mm` is parsed but discarded on write, leaving hydrograph rainfall bars permanently empty |
| BUG-13 | Low | `deploy_gcp.sh` | Deployment script builds an unused `bot` image, skips the daily digest scheduler job, and omits officer/web env vars |

---

## BUG-01: Basin map renders zero commune markers on Firestore

- **Severity:** Critical
- **Location:** `projects/shared/src/mekong_shared/firestore_repo.py` (lines 217-264), `projects/frontend/src/components/BasinMap.tsx` (lines 88-91)

### Description
`FirestoreRepository.risk_map()` and `get_commune_risk()` construct `CommuneRisk` instances without populating `lat`, `lng`, or `station_level_m` from the commune document. The frontend filters `riskRows` with `row.lat != null && row.lng != null` before plotting Leaflet circle markers.

### Reproduction steps
1. Configure the backend with `ENVIRONMENT=production` (or `REPOSITORY_BACKEND=firestore`).
2. Run `POST /api/v1/telemetry/sync` to populate commune risks in Firestore.
3. Call `GET /api/v1/communes/risk-map` and inspect the JSON response: every object has `"lat": null, "lng": null, "station_level_m": null`.
4. Open the dashboard at `/km/` and observe the Leaflet basin map.

### Expected behavior
`FirestoreRepository.risk_map()` and `get_commune_risk()` should return `lat=data.get("lat")`, `lng=data.get("lng")`, and `station_level_m` (matching `PostgresRepository` and `MemoryRepository`), so all positioned communes render on `BasinMap`.

---

## BUG-02: Firestore patrol run IDs break alert debouncing and alert log reads

- **Severity:** Critical
- **Location:** `projects/shared/src/mekong_shared/firestore_repo.py` (lines 343-376), `projects/shared/src/mekong_shared/models.py` (lines 215-227)

### Description
`PatrolRun.id` and `SentinelAlert.patrol_run_id` are declared as `int | None`. `FirestoreRepository.save_patrol_run()` assigns Firestore's auto-generated string document ID via `run.model_copy(update={"id": ref.id})`, which skips Pydantic validation. `SentinelPatrol.run()` copies that string into `SentinelAlert.patrol_run_id` and persists it. Subsequent calls to `last_sentinel_alert()` or `recent_sentinel_alerts()` pass the stored dict into `SentinelAlert(**...)`, raising `pydantic.ValidationError`.

### Reproduction steps
1. Run the backend against Firestore (`REPOSITORY_BACKEND=firestore`).
2. Trigger a patrol that dispatches at least one alert (`POST /api/v1/patrol/run`).
3. Call `GET /api/v1/alerts/log`, or trigger a second patrol on the same commune so `last_sentinel_alert()` runs.
4. Observe HTTP 500 / `ValidationError: Input should be a valid integer` on `patrol_run_id`.

### Expected behavior
Change `PatrolRun.id` and `SentinelAlert.patrol_run_id` to `int | str | None` (or `str | None` across all repositories), or store a numeric sequence ID, so reading back `SentinelAlert` documents succeeds on Firestore.

---

## BUG-03: Sentinel 6-hour debounce blocks `WARNING` to `DANGER` escalations

- **Severity:** High
- **Location:** `projects/shared/src/mekong_shared/sentinel.py` (lines 75-89)

### Description
`SentinelPatrol.run()` checks `last = await self._pipeline.repo.last_sentinel_alert(commune_code)` and skips dispatch whenever `now - last.dispatched_at < 6 hours`. It does not compare `current.severity` against `last.risk_tier.severity`.

### Reproduction steps
1. Trigger a patrol where commune `080404` transitions from `NORMAL` to `WARNING` at T+0h. An alert is dispatched and saved.
2. Within 6 hours (for example at T+1h), river water rises above flood stage so `080404` transitions from `WARNING` to `DANGER`.
3. Trigger `POST /api/v1/patrol/run`.
4. Observe `080404` listed in `debounced` and zero `DANGER` alerts dispatched.

### Expected behavior
The 6-hour debounce should only suppress repeated alerts at the same or lower severity (`current.severity <= last.risk_tier.severity`). Escalations to a strictly higher tier (`WARNING` to `DANGER`) must bypass debounce and dispatch immediately.

---

## BUG-04: Concurrent web approvals on a watch run can double-post to Telegram

- **Severity:** High
- **Location:** `projects/backend/src/mekong_backend/routers/watch.py` (lines 75-138)

### Description
While `BotService._watch_action()` wraps Telegram approvals in an `asyncio.Lock`, the HTTP handler `POST /api/v1/watch/runs/{run_id}/approve` reads `run`, verifies `status == PENDING_APPROVAL`, awaits `publisher(text)` over the network, and only writes `status = PUBLISHED` after the Telegram API returns. No lock or atomic compare-and-swap guards the transition.

### Reproduction steps
1. Create a pending watch run via `POST /api/v1/watch/runs`.
2. Send two simultaneous `POST /api/v1/watch/runs/{run_id}/approve` requests (or approve from the web console and Telegram `/watch` at the same time).
3. Both requests read `status == PENDING_APPROVAL` before either finishes calling Telegram, and both post the message to the public broadcast channel.

### Expected behavior
Transition the run atomically in storage (for example, `UPDATE agent_runs SET status = 'publishing' WHERE id = $1 AND status = 'pending_approval' RETURNING id` in Postgres, or a Firestore transaction) before calling `publisher(text)`. Only the winning request publishes; concurrent callers receive HTTP 409.

---

## BUG-05: Unauthenticated subscription management and field-report endpoints

- **Severity:** High
- **Location:** `projects/backend/src/mekong_backend/routers/subscriptions.py` (lines 20-43), `projects/backend/src/mekong_backend/routers/communes.py` (lines 150-176)

### Description
`GET`, `POST`, and `DELETE /api/v1/subscriptions` accept any `chat_id` with no authentication dependency. `POST /api/v1/communes/{commune_code}/reports` also accepts unauthenticated requests with no rate limit or verification.

### Reproduction steps
1. Without any `Authorization` header, send `POST /api/v1/subscriptions` with `{"chat_id": "123456", "commune_code": "080404"}` or `DELETE /api/v1/subscriptions/123456/080404`. The API returns 201 or 200 and modifies another user's alerts.
2. Without any `Authorization` header, send repeated `POST /api/v1/communes/080404/reports` requests with `{"status": "water_reached", "reporter_label": "Chief"}`. All are persisted and shown on the public commune page.

### Expected behavior
Guard `/api/v1/subscriptions` with `require_admin` (since farmers manage subscriptions through the Telegram bot, not the public web UI). Require either an officer session or rate limiting plus spam controls on `POST /api/v1/communes/{commune_code}/reports`.

---

## BUG-06: Automatic watch runs via `BackgroundTasks` risk termination on Cloud Run

- **Severity:** High
- **Location:** `projects/backend/src/mekong_backend/routers/patrol.py` (lines 24-52), `projects/scripts/deploy_gcp.sh` (line 116)

### Description
`POST /api/v1/patrol/run` queues up to `watch_auto_max_runs` calls to `_auto_watch()` using FastAPI `BackgroundTasks`. Each watch run invokes the Gemini ReAct advisor, which takes several seconds. `deploy_gcp.sh` deploys Cloud Run with default request-based CPU allocation and `--min-instances 0`, where CPU is throttled immediately after the HTTP 200 response returns.

### Reproduction steps
1. Deploy the backend to Cloud Run using `projects/scripts/deploy_gcp.sh`.
2. Trigger `POST /api/v1/patrol/run` when at least one commune escalates into `WARNING` or `DANGER`.
3. Observe HTTP 200 returning immediately with `"watch_runs_queued": 1`, while `_auto_watch` stalls, times out, or never writes the `AgentRun` because the container is throttled or scaled to zero.

### Expected behavior
Enqueue watch runs onto a durable queue (Cloud Tasks) or run them inside a dedicated async worker/Cloud Run Job, or enable `--no-cpu-throttling` if keeping in-process background work.

---

## BUG-07: Missing Firestore composite indexes and full-collection scans

- **Severity:** High
- **Location:** `projects/shared/src/mekong_shared/firestore_repo.py` (lines 354-360, 415-421, 441-484)

### Description
1. `last_sentinel_alert()` filters on `commune_id` and orders by `dispatched_at DESC`. `recent_turns()` filters on `chat_id` and orders by `created_at DESC`. Firestore rejects both queries with `FAILED_PRECONDITION: The query requires an index` unless composite indexes are deployed, and no `firestore.indexes.json` exists.
2. `list_field_reports()` and `list_agent_runs()` stream every document in the collection and sort in Python, causing read costs and latency to grow linearly with history.

### Reproduction steps
1. Point the backend at a fresh Firestore database created by `deploy_gcp.sh`.
2. Send a message to the Telegram advisor (triggering `recent_turns`) or run a patrol escalation (triggering `last_sentinel_alert`).
3. Observe Firestore `FailedPrecondition` errors in backend logs.

### Expected behavior
Commit a `firestore.indexes.json` defining composite indexes for `sentinel_alerts (commune_id ASC, dispatched_at DESC)`, `conversation_turns (chat_id ASC, created_at DESC)`, `field_reports (commune_code ASC, reported_at DESC)`, and `agent_runs (status ASC, created_at DESC)`, deploy it in `deploy_gcp.sh`, and push `order_by` + `limit` into the Firestore queries for field reports and agent runs.

---

## BUG-08: Firestore `last_sync_age_minutes()` is inverted and breaks at 0 seconds

- **Severity:** Medium
- **Location:** `projects/shared/src/mekong_shared/firestore_repo.py` (lines 147-156)

### Description
`last_sync_age_minutes()` loops over the four hardcoded station IDs and computes `latest = max(latest, (now - fetched).total_seconds())`. Taking the maximum elapsed time returns the age of the *oldest* station instead of the most recent sync. If one station has been offline for hours while three stations synced 1 minute ago, `/api/v1/health` reports `OFFLINE`. In addition, if all stations synced within the current second (`latest == 0.0`), `if latest else None` returns `None`, reporting `UNKNOWN`.

### Reproduction steps
1. On Firestore, have three stations synced 1 minute ago and one station stale for 3 hours.
2. Call `GET /api/v1/health`.
3. Observe `mrc_station_connection: "OFFLINE"` even though 3 of 4 stations are live.

### Expected behavior
Track the minimum elapsed time across stations (matching Postgres's `now() - max(fetched_at)`), initialize with `None` instead of `0.0`, and read the station roster from config rather than hardcoding 4 IDs.

---

## BUG-09: Telegram `/watch <commune name>` rejects commune names

- **Severity:** Medium
- **Location:** `projects/bot/src/mekong_bot/service.py` (lines 341-348)

### Description
The `/watch` picker message instructs officers: `Or send /watch <commune name> — e.g. /watch Batheay`. When an argument is supplied, line 346 calls `self._commune(query)`, which only performs an exact code lookup (`gazetteer.get(code)` / `repo.get_commune(code)`) and never calls `gazetteer.search(query)`.

### Reproduction steps
1. Add your Telegram chat ID to `OFFICER_TELEGRAM_IDS`.
2. Send `/watch Batheay` to the bot.
3. Observe the reply: `Could not find "Batheay".`

### Expected behavior
Mirror `/risk` and `/subscribe`: if `query` is not a 6-digit code match, call `self.pipeline.gazetteer.search(query, limit=1)` (or present disambiguation buttons when multiple communes match) before returning not found.

---

## BUG-10: Single noisy gauge tick can trigger false `WARNING` alerts

- **Severity:** Medium
- **Location:** `projects/shared/src/mekong_shared/mrc.py` (lines 113-123), `projects/shared/src/mekong_shared/risk.py` (lines 73-75)

### Description
`rate_of_rise_m_per_hr()` calculates `(latest.level_m - earlier.level_m) / span_hrs` using only two measurements. Spike and range QC checks (`_check_spike`, `_check_range`) exist only in `evidence.py` and are never executed during `Pipeline.poll_station()`. A single transient sensor glitch of +0.30 m on the latest 15-minute reading produces a 3-hour rate of +0.10 m/hr, crossing `RATE_PULSE_M_PER_HR` (0.08 m/hr) and firing `WARNING` alerts across every commune attached to that station.

### Reproduction steps
1. Feed a station series where all readings are 5.00 m except the final 15-minute tick at 5.30 m.
2. Run `Pipeline.sync()` and `SentinelPatrol.run()`.
3. Observe every commune assigned to that station jump to `WARNING` (`RIVER_PULSE`) and dispatch alerts, even though `GET /api/v1/communes/{code}/evidence` flags the series as a spike warning/failure.

### Expected behavior
Run lightweight range and spike validation inside `MRCTelemetryClient` or `Pipeline.poll_station()` before persisting and classifying, and compute `rate_of_rise_m_per_hr` using a smoothed or median-filtered slope (or require at least two consecutive elevated readings) before triggering `RIVER_PULSE`.

---

## BUG-11: Khmer bulletin polishing ignores Gemini model fallback chain

- **Severity:** Medium
- **Location:** `projects/shared/src/mekong_shared/bulletin.py` (lines 51-57)

### Description
`GeminiTextClient.generate()` calls `self._settings.gemini_text_model` directly instead of iterating through `rotator_for(self._settings.gemini_model_chain)`. Both `adk_agent.py` and `stt.py` use `ModelRotator`.

### Reproduction steps
1. Configure `GEMINI_TEXT_MODEL` to a model returning HTTP 429 or 503, and configure a working model in `GEMINI_FALLBACK_MODELS`.
2. Call `POST /api/v1/communes/080404/assess`.
3. Observe that `BulletinBuilder.build()` catches the exception and returns the raw unpolished Khmer template without attempting any fallback model.

### Expected behavior
Use `rotator_for(self._settings.gemini_model_chain)` inside `GeminiTextClient.generate()` so bulletin polishing shares the same per-model cooldowns and fallback behavior as the advisor and STT.

---

## BUG-12: Station rainfall is parsed from MRC but never persisted

- **Severity:** Low
- **Location:** `projects/shared/src/mekong_shared/postgres_repo.py` (line 299), `projects/shared/src/mekong_shared/firestore_repo.py` (lines 77-86, 128), `projects/shared/src/mekong_shared/models.py` (lines 95-110)

### Description
`MRCTelemetryClient._measurements()` parses `rain_mm = row.get("r")`, and `HydrographChart` expects `rain_mm` from `/api/v1/telemetry/hydrograph/{station_id}`. However, `StationSnapshot` has no `rain_mm` field, `PostgresRepository.save_observation()` hardcodes `None` for `rainfall_mm`, and `FirestoreRepository.telemetry_series()` hardcodes `None`.

### Reproduction steps
1. Run `POST /api/v1/telemetry/sync` against live MRC data.
2. Call `GET /api/v1/telemetry/hydrograph/033401?hours=168`.
3. Observe `"rain_mm": null` on every point in the response.

### Expected behavior
Add `rain_mm: float | None = None` to `StationSnapshot`, populate it from `latest.rain_mm` in `MRCTelemetryClient.fetch_station()`, and persist/read it in both `PostgresRepository` and `FirestoreRepository`.

---

## BUG-13: `deploy_gcp.sh` leaves production partially wired

- **Severity:** Low
- **Location:** `projects/scripts/deploy_gcp.sh` (lines 105-153)

### Description
1. Line 107 builds and pushes `${IMAGE_BASE}/bot:latest` via Cloud Build, even though production uses webhook mode inside `mekongpulse-backend` and never deploys the `bot` image.
2. Step 8 creates the 15-minute `mekongpulse-sentinel-patrol` Cloud Scheduler job, but does not create the daily 07:00 `POST /api/v1/digest/send` job that exists in self-hosted cron (`server_digest.sh`).
3. Step 8 does not pass `OFFICER_PASSCODE`, `OFFICER_TELEGRAM_IDS`, or `WEB_BASE_URL` to Cloud Run, so officer sign-in falls back to `ADMIN_TOKEN`, Telegram `/watch` is disabled, and channel links use the hardcoded default URL.

### Reproduction steps
1. Run `./projects/scripts/deploy_gcp.sh` in dry-run mode and inspect steps 5 and 8.
2. Observe the unused `bot` build, missing digest scheduler job, and omitted environment variables/secrets.

### Expected behavior
Remove the unused `bot` image build in `deploy_gcp.sh` (or gate it behind a flag), add the daily `0 7 * * *` `Asia/Phnom_Penh` Cloud Scheduler job for `/api/v1/digest/send`, and wire `OFFICER_PASSCODE`, `OFFICER_TELEGRAM_IDS`, and `WEB_BASE_URL` into the Cloud Run service update.
