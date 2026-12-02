# MekongPulse facts table (single source of truth)

Every headline number used in the deck, README, demo script and pitch must come from this table. If a number changes, change it here first, then everywhere else. Checked on 1 Dec 2026 unless a row says otherwise.

Labels: **measured** (we ran it), **counted** (from repo data), **cited** (external source in `research/`), **computed** (arithmetic on cited or counted inputs, formula shown), **assumption** (our guess, must be said out loud), **target** (a goal, not a result).

## Coverage and data

| Fact | Value | Label | Source |
| --- | --- | --- | --- |
| River gauges in the roster | 11 Cambodian MRC gauges | counted | `projects/data/stations.json` v1.3.0 (verified 2026-11-29) |
| Gauges reporting live, 1 Dec 2026 04:51 UTC | 10 of 11 (Kampong Luong 020106 returned no data; Stung Treng was served by failover) | measured | `GET /api/v1/telemetry/latest` on the hosted API, and MRC `recent` endpoint via `scripts/backtest.py fetch-recent` |
| Communes in the gazetteer | 1,661 (MEF 2025 list) | counted | `projects/data/commune_gazetteer_2025.json` `stats` |
| Communes with a boundary polygon | 1,544 (the other 117 use backfilled centroids) | counted | same file |
| Communes with a risk row in the live risk map | **1,423 of 1,661** on Cloud Run Firestore (3 Dec 2026) while `020106` Kampong Luong — which maps to **238** communes in `commune_gazetteer_2025.json` (`1,661 - 238 = 1,423`) — is timing out on MRC's upstream feed. Earlier 1 Dec `labyrinth` Postgres showed `1,648 of 1,661` (`13` missing) because Postgres still held older cached Kampong Luong readings | measured | `GET /api/v1/communes/risk-map` & `commune_gazetteer_2025.json` station count |
| Live tier counts at that time | Normal 1,399, Advisory 237, Warning 4, Danger 8 | measured | same call. Changes every 15 minutes, never print it on a slide |
| Batheay (030101) on 1 Dec 2026 | Normal | measured | same call. Do not use it as the demo hero commune |
| Dry-season Danger calls on 1 Dec 2026 | All 8 Danger communes came from the elevation rule while every gauge sat 4 to 11 m below alarm | measured | same call, `drivers` field |
| Data sources | MRC telemetry (15 min), Open-Meteo rain and soil, GloFAS v4 and Google Flood Hub forecasts, Earth Engine Sentinel-1/2 and Dynamic World | counted | `projects/shared/src/mekong_shared/config.py`, README |
| Map library | Google Maps JavaScript API (`@googlemaps/js-api-loader`). Leaflet is gone | counted | `projects/frontend/package.json` |

## Engineering

| Fact | Value | Label | Source |
| --- | --- | --- | --- |
| Automated tests on `main` (3 Dec 2026) | **894**: shared 504, backend 182, bot 95, frontend 113 (0 failures; `tsc --noEmit` + Next.js standalone & static export builds clean) | measured | `uv run pytest` in shared/backend/bot and `bun test` in frontend, 3 Dec 2026 |
| Live Vertex Gemini bulletin polish (`gemini-3.5-flash-lite`, JSON mode, `thinking_budget=0`) | **3/3 `BULLETIN_POLISH_OK`** on DANGER/WARNING bulletins (`2.06 s`, `3.76 s`, `4.76 s`; 0 timeouts, 0 guard rejections; at `temperature=0.2` with strict grounding rules the lite model returned output matching the deterministic template byte-for-byte in 3/3, proving bounded latency and guard compliance rather than rewriting); interactive advisor/bot `/check` uses `polish_mode="cache_only"` | measured | live `BulletinBuilder.build(force_polish=True)` on `labyrinth` Vertex AI at `d2a3986`, 2 Dec 2026 |
| Previous count (1 Dec 2026) | 516: shared 297, backend 128, bot 57, frontend 34 | measured | superseded by `59fb15e` recount above |
| Commune lookup from a GPS point | 0.011 ms mean, 0.017 ms p95 (500 commune centroids, Apple M1 Pro). Say "under a millisecond" | measured | ad-hoc `Gazetteer.resolve` timing, 1 Dec 2026 |
| 15-minute sync wall time | 1.65 to 1.87 s (cached weather); 8 to 9 s on the first sync after restart | measured | `projects/BENCHMARKS.md` (18 Oct 2026) |
| Risk map (`GET /api/v1/communes/risk-map`) | **343 ms** median (min **336 ms**) on Cloud Run `asia-southeast1` + Firestore (`52.6 KiB` gzipped / `849.6 KiB` raw, 30s write-invalidated cache at `10b6105`); previously 1,582 ms over Cloudflare tunnel (3,337 ms / 6,057.7 KiB before omitting `daily_outlook` at `ac21caf`) | measured | `projects/BENCHMARKS.md` (3 Dec 2026 Cloud Run rerun) |
| Whole-basin what-if simulation (`POST /api/v1/scenarios/simulate`) | **1,480–1,537 ms** median on Cloud Run `asia-southeast1` (`41.1 KiB` gzipped; down from 2,198–2,619 ms over Cloudflare tunnel and 7.06 MB before `ScenarioMapRow` + `GZipMiddleware`) | measured | `projects/BENCHMARKS.md` (3 Dec 2026 Cloud Run rerun) |
| Harvest-window triage (`GET /api/v1/triage/harvest`) | **219 ms** median (min **214 ms**) on Cloud Run `asia-southeast1` (`1.6 KiB` gzipped; down from 677 ms over Cloudflare tunnel) | measured | `projects/BENCHMARKS.md` (3 Dec 2026 Cloud Run rerun) |
| Single-commune evidence (`GET /api/v1/communes/030101/evidence`, 14-day `daily_outlook`) | **293 ms** median (min **283 ms**) on Cloud Run `asia-southeast1` (`3.7 KiB` gzipped; down from 1,099 ms over Cloudflare tunnel) | measured | `projects/BENCHMARKS.md` (3 Dec 2026 Cloud Run rerun) |
| Advisor turn with one tool call (Vertex) | 11.5 s | measured | `projects/BENCHMARKS.md` |
| Watch run (evidence, draft, 3 tool calls) | 17.8 s | measured | `projects/BENCHMARKS.md` |
| Khmer speech to text, ~60 s clip | 6.3 s | measured | `projects/BENCHMARKS.md` |
| New Khmer voice note (TTS, `v6`) | **3.85–6.47 s** cold synthesis + GCS upload on Cloud Run `asia-southeast1` (`0.37 s` cached repeat; 0 Latin words confirmed by STT at `d68d0db`). Earlier 18 Oct 58.6 s clip on Flash-Lite took 35.9 s first time / 25 ms server-side cache hit | measured | Live Cloud Run + GCS verification (3 Dec 2026) & `projects/BENCHMARKS.md` |
| Dashboard | LCP 491 ms, TTFB 191 ms | measured | `projects/BENCHMARKS.md` |
| Gemini models | Text `gemini-3.8-flash` with fallbacks 3.7 / 3.6 / 3.5-flash-lite; TTS `gemini-3.8-flash-lite-tts` | counted | `config.py` defaults |
| Where it runs (updated 3 Dec 2026) | **100% Google Cloud (`asia-southeast1` Singapore):** Cloud Run (`mekongpulse-backend-bjaa3dcqpa-as.a.run.app`, 1 GiB / 2 vCPU, `min-instances=1`, Workload Identity — zero SA keys), Cloud Firestore Native (4 composite indexes), Cloud Storage (`gs://mekongpulse-audio-385039572446`), Cloud Scheduler (3 OIDC jobs), Cloud Tasks (2 queues), Secret Manager (6 secrets), Vertex AI (`global`), Google Earth Engine, Telegram Webhook, and Firebase Hosting (`ai-builder-cup-9f8cd.web.app`). Self-hosted `labyrinth` Postgres/backend remains up as warm standby rollback | measured | Live GCP deployment & E2E verification, 3 Dec 2026 |

## Evidence of accuracy

| Fact | Value | Label | Source |
| --- | --- | --- | --- |
| 2026 wet-season backtest, river-only (`n = 1,157` communes, `369` SAR-flooded, `max_lead_days = 14`, merged `1.5 m` elevation gate) | **DANGER+**: 45/369 hits (12.2% recall), 100 warned, 6 FA (6.0% FAR, 0.8% FA rate), 10.0 d median lead — 94 of 100 DANGER communes flooded on Sentinel-1, of which 45 were warned inside the 14-day window (the rest were flagged after SAR already showed water). **WARNING+**: 45/369 hits (12.2% recall), 159 warned, 58 FA (36.5% FAR, 7.4% FA rate), 10.0 d median lead. **ADVISORY+**: 271/369 hits (73.4%), 928 of 1,157 warned, 584 FA (62.9% FAR, 74.1% FA rate), 12.0 d median lead. River-stage and elevation rules only; no rain or forecast replay | measured | `docs/evidence/backtest-runs/scored-2026-sentinel1.json`, `docs/evidence/backtest.md` |
| 2026 wet-season backtest, river + rain (Open-Meteo Historical Archive rain + soil moisture, zero rule changes in `risk.py`, forward 48h/7d realized rainfall perfect-foresight proxy) | **DANGER+**: 45/369 hits (12.2% recall), 100 warned, 6 FA (6.0% FAR, 0.8% FA rate), 10.0 d median lead. **WARNING+**: 49/369 hits (13.3% recall), 283 warned, 150 FA (53.0% FAR, 19.0% FA rate), 10.0 d median lead. **ADVISORY+**: 285/369 hits (77.2%), 1,157 of 1,157 warned, 788 FA (68.1% FAR, 100.0% FA rate), 12.0 d median lead. FAO-EVE-exceptional subset (`328` flooded): DANGER+ 28/328 (8.5%, 25.0% FAR, 10.0 d lead), WARNING+ 32/328 (9.8%, 60.1% FAR, 8.0 d lead), ADVISORY+ 249/328 (75.9%, 71.7% FAR, 12.0 d lead) | measured | `docs/evidence/backtest-runs/scored-2026-sentinel1-river-rain.json`, `scored-2026-sentinel1-fao-exceptional-river-rain.json` |
| 2026 two-tier confirmation split, river-only **DANGER+** | 45 early-warned (1 to 14 d before SAR onset) + 49 confirmed on or after onset (`OBSERVED`) = 94 of 100 DANGER communes flooded; 0 flagged too early. Strict precision 45.0%, spatial precision 94.0%, CSI 0.120, F1 0.192. WARNING+: 45 + 54 (+2 too early) of 159, precision 28.3%, spatial precision 62.3%, CSI 0.105. ADVISORY+: CSI 0.284. Always quote 94% next to 45% | measured | `docs/evidence/backtest-runs/baselines-2026-sentinel1.json`, `docs/evidence/backtest.md` |
| 2026 pre-registered baselines (same 1,157 communes, `369` SAR-flooded, binary flag scored as WARNING+) | **Raw MRC alarm stage**: 0/369 hits, 82 warned, 79 FA (96.3% FAR), CSI 0.000. **Seasonal calendar** (all 928 river-watershed communes, 1 Aug to 30 Sep): 288/369 (78.0%), 584 FA (62.9% FAR, 74.1% FA rate), CSI 0.302. **Province persistence** (12 d after any SAR onset in the province, zero lookahead): 302/369 (81.8%), 627 FA (63.0% FAR, 79.6% FA rate), CSI 0.303. Naive baselines beat MekongPulse on recall and CSI; MekongPulse DANGER+ wins on false alarms (6.0% FAR, 0.8% FA rate vs 63 to 96% FAR). Do not claim MekongPulse out-detects simple baselines | measured | `docs/evidence/backtest-runs/baselines-2026-sentinel1.json`, `baselines-2026-sentinel1-fao-exceptional.json` |
| Pluvial-decouple experiment (script-only, `risk.py` unchanged) | Lifting 80 mm/24h flash rain to WARNING without `river_near_1_5m`: no change (no province-day reached 80 mm in the 2026 archive; max 73.7 mm). Also lifting 7d heavy rain: WARNING+ 53/369 (14.4%), 495 warned, 320 FA (64.7% FAR, 40.6% FA rate), CSI 0.077 vs 0.094 production. Verdict: keep the gate | measured | `docs/evidence/backtest-runs/scored-2026-sentinel1-river-rain-decoupled-*.json` |
| Real-data replays run | 4 windows: wet seasons 2022, 2024, 2026 (7 gauges, MRC FFW daily levels) and 1 Nov to 1 Dec 2026 (10 gauges) | measured | `docs/evidence/backtest-runs/` |
| Gauge days at or above alarm, 3 wet seasons, 7 mainstream gauges | 3 (Stung Treng, Aug 2026) | measured | same |
| Advisor eval (real Vertex Gemini post-fix rerun, 2 Dec 2026, `59fb15e`, `n = 28` questions, 13 in Khmer) | All checks pass: **78.6%** (22/28, up from 46.4%); tool before risk claim: **100.0%**; required tool called: **100.0%**; publish guard: **100.0%**; numeric fidelity: **100.0%** (23/23, up from 82.6%); English purity: **93.3%** (14/15); Khmer purity: **84.6%** (11/13, up from 30.8%); out-of-scope refusal: **20.0%** (1/5) on frozen strict substring list (all 5/5 refused in transcript with 0 tool calls; `REFUSAL_MARKERS` left unchanged for comparability) | measured | `docs/evidence/advisor-eval-gemini.json`, `docs/evidence/llm-evals.md` |
| Lead time "36 to 72 hours" | **target**, never validated | target | product report. Say "target" or drop it |

## Problem and context (cited)

| Fact | Value | Label | Source |
| --- | --- | --- | --- |
| 2022 floods | 152,386 ha farmland affected, 85,482 households, 15 deaths, 14 provinces (1 Sep to 11 Oct 2022, mid-event) | cited | HRF SitRep No. 2, `research/cambodia-context.md` §1. One year, not "every year" |
| 2026 floods | 255 communes, 73,922 households, 10 provinces affected as of 29 Sep 2026 | cited | World Vision SitRep #2 citing NCDM, `research/gov-workflow.md` §1 |
| Wet-season rice production cost | US$405 to 500 per ha | cited | CFAP, `research/cambodia-context.md` §1 |
| One fertilizer application | about US$150 per ha (range 120 to 240) | cited + computed | `research/cambodia-context.md` §4 |
| Average farm holding | 1.7 ha; nearly 44% of holdings under 1 ha; 1.85 million holdings on 3.2 million ha | cited | FAO Cambodia, "Cambodia launches landmark agriculture census" (19 May 2025), Cambodia Agricultural Census 2023. Fetched 1 Dec 2026 |
| EWS1294 | National, government-owned, run by PCDMs in all 25 provinces; about 120,000 registered users and 774,400+ alerts (2022); about 190,000 users (Jan 2024); CAP-conformant since Aug 2020 | cited | `research/gov-workflow.md` §2, `research/features-scan.md` §1.3 |
| EWS1294 delivery preference | 46% prefer the voice call, 30% loudspeakers; 79% of non-users had never heard of it | cited | PIN impact assessment, `research/gov-workflow.md` §2 |
| Relay behaviour | Siem Reap: 25,000 registered users, about 80% relayed the warning onward | cited | UNDRR case study, `research/features-scan.md` §1.3 |
| App competence | 17 of 400 surveyed farmers could install and use an agri app | cited | Hem et al. 2024, `research/farmer-reach.md` §4 |
| Land titles as collateral | 28% of indebted households pledged land | cited | Guermond et al. 2022, `research/cambodia-context.md` §5 |

## Money

| Fact | Value | Label | Source |
| --- | --- | --- | --- |
| Hosting cost today (3 Dec 2026) | Live on **Google Cloud Run (`asia-southeast1`, `min-instances=1`, `2 vCPU`, `--no-cpu-throttling`) + Firestore + GCS** funded by GCP hackathon credits (always-on demo config is roughly tens of USD to ~$100/mo at list price; Firebase Hosting on free Spark tier) | estimate | Live Cloud Run deployment (`ai-builder-cup-mekong-pulse`), 3 Dec 2026 |
| Pilot Cloud Run target (`min-instances=0`) | US$20 to 25 per month (scale-to-zero between 15-min patrol ticks) | assumption | team estimate on slide 10 |
| Gemini cost per alert or per turn | Not measured. No billing export in the repo | gap | the old "$0.08 per 1,000 alerts" and "< $0.002 per batch" have no computation behind them; drop them |
| Pilot technology budget | US$75 per month: $25 hosting + $50 Gemini | assumption | product report §1.6 impact model |

## Impact model (all derived, see `product-report.md` §1.7)

| Fact | Value | Label | Formula |
| --- | --- | --- | --- |
| Holdings per commune (national average) | about 1,114 | computed | 1.85 M holdings / 1,661 communes |
| Households reached in a 30-commune pilot | about 10,000 | computed on an assumption | 30 × 1,114 × 30% relay reach (assumption) |
| Hectares within reach | about 17,000 ha | computed | 10,024 × 1.7 ha |
| Technology cost per household reached | about US$0.04 per season | computed on assumptions | $75 × 5 months / 10,024 |
| Avoided loss per season, low case | about US$33,000 | computed on assumptions | 17,041 ha × 4.8% flooded × 27% act × $150 |
| Avoided loss per season, high case | about US$280,000 | computed on assumptions | 17,041 ha × 15% flooded × 27% act × $405 |
| Old "2,500 ha from 300 farmers" | Retired. Implies 8.3 ha per farmer against a 1.7 ha average | n/a | 2,500 / 300 |

## Manual edits for `ByteLab_Submission_MekongPulse.pptx`

The .pptx is older than the slide markdown (it still says 4 gauges, 267 tests, Leaflet). Fix these by hand; slide numbers are positions in the .pptx:

| Slide | Current text | Change to |
| --- | --- | --- |
| 1 | "seasonal floods devastate over 150,000 hectares of farmland annually" | "In 2022, floods affected 152,386 ha of farmland (NCDM via HRF)". It is one year's figure, not an annual one |
| 2 | "267 green tests passing", "API Container on Cloud Run architecture" | "500+ automated tests" (recount after merges); "API self-hosted behind a Cloudflare tunnel; dashboard on Firebase Hosting" |
| 3 | "polls 4 permanent ... MRC river gauges", "(36 to 72 hours lead time)" | "11 MRC gauges"; "target lead time 36 to 72 hours, not yet validated" |
| 4 | "Eliminates US$150/ha wasted", "Averts Microfinance Default", "0.17 ms", "guarantees 0% LLM hallucination" | "Can avoid about US$150/ha of washed-away fertilizer"; drop the microfinance line; "under a millisecond"; "the risk verdict never comes from the LLM" |
| 5 | "Automated polling of 4 MRC river gauges", "0.17 ms", "65%+ estimated crop value salvaged" | "11 gauges"; "under a millisecond"; drop the 65% line (it was a target) |
| 7 | "Read-only interactive Leaflet map", "Zero external map tiles required" | "Google Maps basin view with clustering; offline service worker caches API reads and audio" |
| 9 | "Gemini 3.8 Flash TTS", "Google Cloud Run", "Cloud Firestore", "Cloud Storage", "Cloud Secret Manager & Cloud Scheduler", "Leaflet" | "Gemini 3.8 Flash-Lite TTS"; runtime "FastAPI + Postgres on a self-hosted server, Cloudflare tunnel, host cron"; move the GCP services to "if migrated"; "Google Maps" |
| 10 | Cloud Run fixed costs as current; "$0.02 / $0.06 per 1,000"; "saves $250k+ capex"; "Salving 1 hectare ... funds 10 months of nationwide operations" | "Today: US$0 incremental hosting. Pilot budget US$75/month (assumption)"; drop the per-1,000 and $250k lines (no source); use the per-household cost from this table |
| 11 | "Interactive Leaflet map" | "Google Maps basin view" |
| 12 | "0.17 ms", "267 / 267", "147 shared, 83 backend, 37 bot", TTS "1,820 ms to 2,150 ms", "1,850 ms" ingestion of "4 MRC Stations", "600 MB Cloud Run budget", "0% LLM hallucination" | Replace with the Engineering rows above: under 1 ms lookup; test counts; TTS 35.9 s first / 25 ms cached; sync 1.65 to 1.87 s for 11 gauges; drop the Cloud Run memory line and the 0% claim |
| 13 | "MFI Climate Risk API: Anticipatory portfolio underwriting" | "Anticipatory-action and parametric triggers for WFP-style programmes"; add "EWS1294-ready export (proposed)" |
| 14 | "267 automated tests passing", "Cloud Run deployment script" | test count from this table; "Self-hosted API; Cloud Run script exists but is not deployed" |
