---
id: REPORT-PROD-002
document_type: product_report
title: MekongPulse Product Specification Report
project_name: "MekongPulse"
version: 1.9.0
status: approved
last_updated: 2026-11-30
owners: ["@bytelab-lead", "@tech-lead", "@product-manager"]
profile: "Enterprise"
competition: "Google Cloud AI Builder Cup 2026 (JAPAC)"
theme: "Sustainability & Social Impact"
---

# Product Report: MekongPulse

## 1. Lean Canvas

### 1.1 Problem statements

1. **Unactionable Hydrological Telemetry**: The existing forecast layers stop at the hazard. Google Flood Hub publishes riverine forecasts for 150+ countries including Cambodia, and the Mekong River Commission (MRC) publishes raw station elevations (e.g. "Prek Kdam at 6.33m"), but commune leaders and farmers cannot translate either into field-level flood arrival timing or crop danger. Impact: In 2022, 152,386 ha of agricultural land was affected across 14 provinces (85,482 households, 15 deaths; NCDM/HRF SitRep No. 2), and a lost season puts the US$405–500/ha production cost of wet-season rice at risk (CFAP).
2. **The Last-Mile Warning Gap**: Existing civic alert systems (e.g. EWS 1294) deliver hazard-generic messages (storm, UV, preparedness) but no agronomic guidance. Impact: Farmers fail to accelerate harvests, or spend roughly US$150/ha on a fertilizer application that heavy rain washes away (single-application cost range US$120–240/ha).
3. **Microfinance Debt Collateral Default**: Roughly 28% of indebted rural households have pledged land titles as loan collateral (six MFIs hold ~75% of microloans; a land title corresponds to loans of about US$4,700). Flood crop losses turn default into land loss, structural poverty, and forced migration to urban garment factories or cross-border labor.

#### Existing alternatives

- Google Flood Hub (free, riverine-only, covers Cambodia; expert data layer and email summaries; Google labels it "informational purposes only"; no crop advice).
- MRC flood forecasting (138 stations, 22 mainstream forecast points; bulletins re-disseminated by National Mekong Committees, agencies and media) and the One Mekong app.
- Official EWS 1294 IVR voice calls (~118,000 subscribers; hazard and preparedness messages, no agronomic guidance; subscription-based, SIM churn caps reach).
- MOWRAM Facebook text bulletins (unstructured PDF images; inaccessible to low-literacy farmers) and the FAO/MOWRAM PEARL agrometeorological bulletin (text, via Telegram/Facebook).
- Crop-stage advisory tools with no hazard trigger: IRRI Rice Crop Manager, AfricaRice RiceAdvice, AKILIMO (stage captured through extension workers, not per farmer on a messaging channel).
- Informal word-of-mouth warnings from upstream fishermen (uncalibrated, late).

### 1.2 Customer segments

MekongPulse reaches farmers through relay people and serves officials and extension advisors directly; the split is a product rule, not an implementation detail (`research/farmer-reach.md`):

- **Farmers (PER-002) — reached through relay people.** Smallholder rice farmers across flood-prone lowlands in Kandal, Kampong Cham, Prey Veng, and Battambang. Direct-to-farmer delivery is relay-mediated: commune chiefs, extension officers, co-op staff, and family members forward spoken Khmer bulletins and play the public commune page aloud. The Telegram bot remains a fan-out and ground-truth surface (alerts, `/report`), not an assumption of direct farmer adoption — rural reach is Facebook/Messenger/TikTok, Telegram's observed role in Cambodia is broadcasting to the relay layer, and surveyed app-install competence is minimal.
- **Commune chiefs and disaster committees (PER-001) — all channels.** The chief (_Mekhum_) receives alerts, forwards voice bulletins to village loudspeakers, uses the web console read-only for situational awareness and coordination, and works the officer assistant (draft on Telegram; draft → publish on its dedicated web page).
- **Extension advisors and agri-sector staff (PER-004) — officer assistant.** District/provincial extension officers, co-op staff, and programme officers are the trained-users audience for the officer assistant: they verify a commune's evidence, draft bilingual status updates, and publish to the broadcast channel after signing in with the officer passcode (a short-lived session; the admin token never reaches the browser). They can type or speak their questions and drafts in Khmer.
- **Secondary audience (web console):** district/provincial disaster management offices (PCDM), agricultural cooperatives and contract-farming exporters (e.g. AMRU Rice) scheduling combines ahead of regional surges, and NGO anticipatory-action programme staff.
- **Sellers, traders and the general public — public signal only.** Rice collectors, millers and dryers follow the same public Telegram broadcast channel and read-only console as everyone else. MekongPulse deliberately does not sell buyers a harvest-timing advantage: field evidence on Cambodian paddy markets documents a buyer-side information gap, inaccurate weighing and price pressure on distressed farmers, so seller-specific feeds, "verified buyer" access and distress rankings are ruled out by design (`research/sellers-market.md`). The sourced pitch is narrow: the price is published (CRF publishes district wet-paddy prices on Telegram every 1–3 days during harvest as JPG, no archive), the forward-looking commune harvest risk is not.
- **Tertiary audience (roadmap): anticipatory-action and insurance programmes.** WFP-style anticipatory cash programmes and parametric crop-insurance schemes that need an auditable, commune-level trigger. We do not sell risk scores to lenders: a credit-risk feed would let a lender tighten terms on exactly the farmers a flood is about to hit (`research/sellers-market.md` §6 documents the same asymmetry with paddy buyers).
- **Early adopters**: 30 high-vulnerability communes within the Tonle Sap and Bassac flood corridors (e.g. communes of Koh Thom district in Kandal, Peam Chor district in Prey Veng, and Moung Ruessei district in Battambang).

### 1.3 Unique value proposition (UVP)

- **Core pitch**: The defensible slot is hazard × stage × spoken Khmer. Flood Hub and the MRC publish the hazard, IRRI-style tools deliver agronomy with no hazard trigger, and no product in Cambodia delivers agronomic instructions as spoken Khmer. MekongPulse joins public river telemetry and rain forecasts to each farmer's stored rice stage and delivers the resulting directive as a Khmer voice note, shareable by relay people through the public Telegram channel and a Khmer-first commune page, with a read-only coordination console and an officer assistant (draft → publish) for commune and district officials and extension advisors.
- **Analogy**: "An AI agronomist in every farmer's phone, and a command picture for every commune chief."

### 1.4 Proposed solution

1. **Autonomous Hydro-Meteorological Ingestion Loop**: Continuously polls live 15-minute water levels, rates of rise, rainfall, and temperature from 11 live Cambodian MRC stations (`014501` Stung Treng, `014901` Kratie, `019802` Kompong Cham, `019806` Neak Luong, `020102` Prek Kdam, `020106` Kampong Luong, `033401` Chaktomuk, `033402` Koh Khel, `430102` Siempang, `550106` Kamrieng, `550107` Phnom Koy) with pre-classification sensor QC, 7-day refreshed 30-day empirical failover offsets, and a 72-hour cache cap. Combines gauge telemetry with Open-Meteo 10-day precipitation, deep soil moisture, multi-model ensembles (WeatherNext 3, ECMWF IFS, GFS), and fused 7–14 day hydrological forecasts from GloFAS v4 and Google Flood Hub.
2. **Spatial Elevation Inundation Reasoner**: Maps gauge surge velocities, 7–14 day forecasts, and per-commune calibrated thresholds against the 2025 MEF administrative gazetteer (all 1,661 of 1,661 communes scorable, including backfilled post-2018 polygonless communes) with coastal and 80 km river-corridor watershed gating to calculate time-to-inundation and assign 4 standardized risk tiers (Normal, Advisory, Warning, Danger).
3. **Per-Farmer Multi-Crop Profiles and Planting-Date Auto-Advance**: Farmers pick their crop type (`RICE`, `VEGETABLES`, or `LIVESTOCK`), rice stage (`TILLERING`, `VEGETATIVE`, `FLOWERING`, `RIPENING`), and optional planting date once in Telegram using plain-language Khmer labels. The profile persists on the commune subscription, automatically drives weekly stage-advance confirmation reminders, and falls back to the conservative ripening posture (INV-03) when unset.
4. **Stage-Aware Agronomic Directives**: The deterministic engine combines current risk tier, 7–14 day forecast outlook, 48-hour and 7-day rainfall, soil moisture (`>= 42%` saturation), crop type, and growth stage to issue ordered field commands in Khmer and English, including emergency harvest mobilization, chemical fertilizer holds, sluice preparation, `ADVISORY` watch actions across every stage, and 3–14 day advance flood preparation.
5. **Pure-Khmer Spoken Audio and Structured Broadcasts**: Gemini (`gemini-3.8-flash-lite-tts`) synthesizes 100% pure-Khmer voice notes (~15–20 s, Khmer numerals, zero Latin characters) playable on low-cost smartphones without reading barriers, paired with structured Markdown written bulletins and safe Telegram HTML broadcasts linking directly to each commune page. Voice notes are content-addressed (`AUDIO_CACHE_VERSION = v5`) from bucketed telemetry so repeated and shared views reuse cached MP3s. Voice input shows a live mic level and rejects silence or clips under 1.2 s / 1.5 KB instead of hallucinating a transcript. Authenticated officers can force-regenerate a commune briefing, bypassing the cache.
6. **Officials' Coordination Console, Satellite Inspector, and Rural 3G PWA (web)**: A read-only bilingual (`km`/`en`) Next.js PWA for commune chiefs, district committees, and NGO partners featuring a Google Maps basin risk map with low-zoom elevated clustering and tappable communes, 7–14 day station hydrographs with P25–P75 uncertainty bands and observed rain bars, a paginated risk register with formula-safe filtered CSV export, and a per-commune Google Earth Engine satellite flood inspector (Sentinel-1 SAR flood extent, Dynamic World 10m water probability, and Sentinel-2 optical imagery). A `v3` service worker caches app shells, API reads, and Khmer MP3 audio for offline rural playback, drops `GET` preflight overhead, adapts basemaps to `Save-Data`, and falls back to local commune search.
7. **Verification, Confidence Scoring, and Ground-Truth Calibration**: Every risk row opens to its deterministic provenance, reading source and age, 4-check QC over the stored station series (gaps, stuck values, spikes, range), cross-source checks (rainfall agreement, upstream coherence, GloFAS coherence, weather ensemble agreement, Flood Hub agreement), a 0–100 6-factor data-driven confidence score, a 5-step bilingual evidence chain, and the MRC-style limitations notice (no LLM in the trust path; `research/farmer-reach.md` §6). Relay people and officials file ground-truth reports ("did water reach the fields?") from Telegram or the web, feeding BigQuery verification exports, per-commune threshold calibration, and Sentinel-1 SAR cross-checks.
8. **Officer Assistant with Actions (dedicated web page + Telegram)**: A first-class traced agentic assistant on `/{locale}/assistant` (and in Telegram) for officials and extension advisors. It grounds answers in station evidence, drafts deterministic bilingual status updates, accepts typed or spoken Khmer/English questions (server-side Gemini STT), and posts approved updates to the public Telegram channel once the officer signs in via HMAC passcode session or Firebase Auth (`officer`/`admin` claims or `OFFICER_ALLOWED_EMAILS`). Replies render as GFM Markdown, the 60-message thread persists locally, and channel-post failures explain the setup step instead of showing raw Telegram errors. A deterministic bilingual daily digest summarizes tier counts, elevated communes, 7-day outlooks, and stale readings for the broadcast channel and bot DMs. A watch-officer inbox lets officers run the agent on a commune, inspect its tool trace and draft, edit it, and approve or reject (with atomic `PENDING_APPROVAL` → `PUBLISHING` locking); allowlisted officers can do the same from Telegram with inline buttons, and `/watch` with no argument offers the five highest-risk communes as one-tap choices. Upward `WARNING`/`DANGER` transitions queue watch runs automatically, and nothing publishes without approval.

### 1.5 Channels and delivery

- **Farmer delivery — relay-mediated.** Farmers are reached through relay people: commune chiefs, extension officers, co-op staff, and family members forward spoken Khmer voice bullets and play the shareable commune page aloud. The interactive Telegram bot (`@MekongPulseBot`) carries the same Khmer audio, the rice-stage onboarding, and the ground-truth `/report` flow; it is a fan-out and verification surface, not an assumption of direct farmer adoption (`research/farmer-reach.md`).
- **Official channel — automated hazard broadcasts and a daily digest**: Sentinel alerts pushed to subscribed users and the public Telegram broadcast channel for commune/agency re-dissemination, now with a bilingual daily digest (admin-guarded `POST /api/v1/digest/send`; bot `/digest`) and a commune-page link on every escalation post. Cell broadcast, SMS and IVR remain with NCDM and EWS 1294; MekongPulse does not duplicate them.
- **Web — coordination, verification and the officer assistant**: the basin risk map answers which communes are escalating, on what station evidence, what directive was issued, and what ground truth has been reported from the field. Public read-only, with visible data sources and thresholds for journalists, NGOs and anticipatory-action partners; officials and extension advisors use the dedicated officer assistant page (draft → publish after passcode sign-in; typed or spoken Khmer input). A public, Khmer-first commune page (`/{locale}/commune?code=XXXXXX`) carries the evidence summary, the voice bulletin and field reports for relay playout. The chosen crop stage is kept in `?stage=`, so a shared link reproduces the same briefing and reuses the same cached voice note.

### 1.6 Financial model

- **Revenue model (proposed; no revenue yet):**
  - Licences for disaster committees and NGOs: a yearly fee per district disaster committee for the commune risk view, approved-bulletin export and coverage reports. The $500/year figure in earlier drafts is a team assumption, not a quote from any buyer.
  - Anticipatory-action trigger feed: commune-level, officer-approved trigger events (readiness and activation) for anticipatory cash programmes. Precedent: WFP's anticipatory action reached 1.2 million people in 2025 and WFP Cambodia committed to pair cash with alerts sent through Cambodia's official early-warning systems (`research/landscape.md` §1.3 [S24][S26]); WFP and RIMES run a Pursat basin trigger with a 7-day readiness and 3-day activation window, and the Anticipation Hub lists six Cambodian anticipatory-action frameworks (`research/features-scan.md` §1.7). IFRC forecast-based financing protocols pre-agree triggers and include early harvest of mature crops as an action (`research/features-scan.md` §1.7). START Network precedent: UNSUPPORTED (not in our research files).
  - Parametric insurance trigger data: the same trigger feed, priced per covered commune per season for an insurer or a donor-backed scheme. No Cambodian parametric flood product is documented in our research files, so this line is UNSUPPORTED as a market claim and stays a hypothesis to test with partners.
  - Agricultural co-ops: a small monthly subscription for harvest-coordination feeds (the $20/month figure is a team assumption).
- **Removed:** the microfinance underwriting API. Selling flood risk to lenders could raise borrowing costs or cut credit for the households most exposed, and 28% of indebted households have already pledged land (`research/cambodia-context.md` §5).
- **Costs today:** US$0 incremental hosting. The API, PostgreSQL and bot run on an existing self-hosted server behind a free Cloudflare tunnel; the dashboard is on Firebase Hosting's free tier. Gemini usage is metered but not yet measured; no billing export is in the repo.
- **Pilot budget (assumption):** US$25/month hosting (the team's own Cloud Run estimate, used here as a hosting budget wherever it runs) plus US$50/month Gemini, so US$75/month. Replace with billing data after the first month.

### 1.7 Impact model and key metrics

Every number below is either cited (source given), counted from repo data, or an assumption we name. Formulas are shown so anyone can redo them. Facts table: `docs/evidence/facts.md`.

**Why the old target was wrong.** "2,500 ha protected from 300 farmer profiles" implies 8.3 ha per farmer. Cambodia's Agricultural Census 2023 puts the average holding at 1.7 ha, with nearly 44% of holdings under 1 ha (FAO Cambodia, "Cambodia launches landmark agriculture census", 19 May 2025). 300 farmers at 1.7 ha cover about 510 ha. The old figure is retired.

**Reach comes from relays, not from profiles.** Farmers rarely install apps (17 of 400 surveyed could; `research/farmer-reach.md` §4). The realistic path is a commune chief, extension officer or co-op leader who plays the Khmer voice note on a loudspeaker or a shared phone. EWS1294 already works this way: 30% of its users prefer loudspeakers, and in Siem Reap about 80% of registered users passed warnings on (`research/gov-workflow.md` §2, `research/features-scan.md` §1.3).

| Step                                              | Value                                | Basis                                                                                                                                                                                                |
| ------------------------------------------------- | ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A. Farm holdings per commune                      | 1,114                                | computed: 1.85 M holdings (Census 2023, FAO) ÷ 1,661 communes (MEF 2025 gazetteer). National average; flood-plain communes differ                                                                    |
| B. Pilot communes                                 | 30                                   | plan                                                                                                                                                                                                 |
| C. Share of holdings that hear a relayed bulletin | 30%                                  | **assumption**, set well below the 80% relay rate seen in Siem Reap because our bulletins are new and not yet official                                                                               |
| D. Households reached                             | 10,024                               | A × B × C                                                                                                                                                                                            |
| E. Average holding                                | 1.7 ha                               | cited, Census 2023 (FAO)                                                                                                                                                                             |
| F. Area in reach                                  | 17,041 ha                            | D × E                                                                                                                                                                                                |
| G. Share of that area flooded in a bad year       | 4.8% (low) or 15% (high)             | low: 152,386 ha affected in 2022 (HRF SitRep No. 2) ÷ 3.2 M ha farmland (Census 2023, FAO). High: **assumption** for communes picked because they flood                                              |
| H. Share of warned households that act            | 27%                                  | **assumption**, borrowed from Rice Crop Manager in the Philippines, where 27% of surveyed farmers received and applied a recommendation (`research/landscape.md` [S36])                              |
| I. Value kept per hectare acted on                | US$150 (low) or US$405 (high)        | low: one fertilizer application not washed away (about US$150/ha, `research/cambodia-context.md` §4). High: wet-season production cost at risk, US$405–500/ha (CFAP); we use the bottom of the range |
| J. Avoided loss per season                        | US$32,866 (low) to US$279,514 (high) | F × G × H × I                                                                                                                                                                                        |
| K. Technology cost per season                     | US$375                               | **assumption**: US$75/month × 5 wet-season months                                                                                                                                                    |
| L. Technology cost per household reached          | US$0.037                             | K ÷ D                                                                                                                                                                                                |

Read the result as "tens of thousands to a few hundred thousand dollars a season, for a few hundred dollars of technology", not as a forecast. Field staff, training and printing are not in K and will cost more than the software. A pilot partner's budget should carry them.

**Metrics we will measure in the pilot (targets, not results):**

- North star: households that heard a relayed bulletin and took the advised action, from a short follow-up call after each Warning or Danger event.
- Reach: households that heard each bulletin, from relay-person logs (commune chief or co-op leader reports a count per playout).
- Accuracy: hit rate, false-alarm ratio and median lead time per tier from the backtest harness (`docs/evidence/backtest.md`), once NCDM or PRISM commune lists or Sentinel-1 flood extents are in hand. Not measured yet.
- Advisor quality: tool-call rate before risk claims, numeric fidelity, Khmer purity and out-of-scope refusal on the 28-question eval set (`docs/evidence/llm-evals.md`). Not yet run against Gemini.
- Lead time: the 36–72 hour figure is a **target**. Nothing in the repo validates it yet.
- Latency: Telegram pin-to-card under 3 s (p95) remains a target; measured API and voice timings are in `projects/BENCHMARKS.md`.

### 1.7.1 Fits into the national warning chain

MekongPulse is a content layer for the system Cambodia already runs. It is not a second alert system.

- **The chain today.** Sub-decrees 30 (2002) and 61 (2006) set up NCDM → PCDM → DCDM → CCDM, with village teams under Direction 315 (2010) (`research/gov-workflow.md` §1). EWS1294 is government-owned, run by PCDMs in all 25 provinces; provincial officials record or pick a message and send it by voice call, loudspeaker and radio to registered users in their area (`research/gov-workflow.md` §2). It has been CAP-conformant since August 2020, so one alert can feed several channels (`research/features-scan.md` §1.3).
- **The gap we fill.** EWS1294 messages are hazard warnings without crop advice, and officials compose them from river levels by hand. MekongPulse gives the PCDM officer a ready Khmer draft for a named commune, the crop instruction, the evidence behind it, and a recorded Khmer voice note.
- **Who presses send.** Always a PCDM official, inside EWS1294. MekongPulse never sends to the public through EWS1294 and never sends SMS or voice calls itself (non-goal 6).
- **EWS1294-ready export (proposed, not built).** For each officer-approved bulletin, export one CAP 1.2 alert: `identifier`, `sender` (the approving officer), `sent`, `status=Actual`, `msgType=Alert`, `scope=Public`; one `info` block in `km` (and one in `en`) with `category=Met`, `event=Flood`, `urgency`/`severity`/`certainty` mapped from our tier (Danger → Immediate/Severe/Likely, Warning → Expected/Moderate/Likely, Advisory → Future/Minor/Possible; mapping to be agreed with the PCDM), `headline`, `description` (the Khmer bulletin), `instruction` (the crop directive), `web` (commune page link), `resource` (the Khmer MP3, so it can be played as a pre-recorded message), and `area` with the commune name, MEF code as a `geocode`, and the commune polygon. The officer downloads the file or the PCDM's EWS1294 dashboard pulls it; nothing is pushed without that officer.
- **Upward reporting stays where it is.** Loss and damage go CCDM → DCDM → PCDM → NCDM through KoBoToolbox and WFP PRISM; we do not build a parallel pipeline (non-goal 8). A read-only feed into PRISM is a roadmap item for a partner to request.

### 1.8 Unfair advantage

- **Zero-hardware infrastructure**: Requires zero custom river buoys or vulnerable physical sensors. Uses verified, permanent intergovernmental telemetry.
- **National administrative gazetteer integration**: Instant spatial geocoding for all 1,661 Cambodian communes using official 2025 MEF datasets.
- **Spoken Khmer vernacular delivery**: Overcomes low literacy through instant Gemini speech synthesis; no surveyed product delivers agronomic instructions as spoken Khmer.
- **Hazard × stage × Khmer combination**: Flood Hub, MRC/One Mekong and EWS 1294 stop at the hazard; Rice Crop Manager, RiceAdvice and AKILIMO stop at agronomy with no hazard trigger; ChivCheat covers cashew disease. None joins river-flood forecasting to per-farmer stage advice (survey in `research/landscape.md`).

---

## 2. Product Requirements Document (PRD)

### 2.1 Executive summary

MekongPulse is an autonomous early warning and agronomic preservation system. The dashboard runs on Firebase Hosting and the API is self-hosted behind a Cloudflare tunnel; a Cloud Run deploy path exists but is not in use. It solves the "last-mile actionability gap" of large-scale hydrological models (such as Google Flood Hub and the Mekong River Commission) by translating raw meter river heights into hyper-local, stage-specific crop preservation directives, delivered as natural spoken Khmer voice notes through relay people and a Khmer-first public commune page, backed by a deterministic evidence layer and ground-truth field reports, with a read-only web console and a traced officer assistant for commune and district officials and extension advisors.

### 2.2 Objectives and success metrics

| Metric name                     | Baseline                              | Target                                                        | Measurement method                                      |
| ------------------------------- | ------------------------------------- | ------------------------------------------------------------- | ------------------------------------------------------- |
| Early warning lead time         | 0 to 12 hours (word of mouth)         | 36 to 72 hours                                                | Inundation prediction timestamp vs physical dike breach |
| Agricultural loss reduction     | US$405–500/ha production cost at risk | Households acting on advice (target set after pilot baseline) | Follow-up call after each Warning/Danger event          |
| Telegram location query latency | N/A                                   | < 3.0 seconds (p95)                                           | Telemetry from pin share to audio/card dispatch         |
| Vernacular audio accessibility  | 0% (Text PDF bulletins)               | 100% of alerts accompanied by audio                           | Automated verification probe on alert dispatch          |

### 2.3 Explicit non-goals (out of scope)

The system MUST NOT attempt to solve the following items in this release:

1. **Custom Physical Sensor Hardware**: The system does not build or maintain physical IoT river buoys, ultrasonic sensors, or weather stations. It strictly consumes existing open public APIs.
2. **2D Hydrodynamic Floodplain Simulation**: The system does not run full Navier-Stokes numerical fluid simulations; it uses empirical rate-of-rise hydraulic head equations.
3. **Emergency Evacuation Dispatch**: The system does not replace national 119 emergency services or manage disaster rescue boats; it focuses on anticipatory agronomic preservation and commune early notice.
4. **Desktop Native Application**: The system is delivered via Telegram and responsive web; native desktop binaries are out of scope.
5. **Farmer-Facing Web Personalization**: The web console MUST NOT collect or require per-farmer crop data, and it serves officials and the public read-only. Rice-stage profiles are collected only in the Telegram bot.
6. **National Alert Duplication**: The system does not build an SMS/IVR/cell-broadcast stack. Those channels belong to NCDM and EWS 1294; MekongPulse feeds official dissemination instead of duplicating it.
7. **Seller/Buyer Advantage Products**: No seller-specific feeds, "verified buyer" access, distress/opportunity commune rankings or harvest-timing products sold to traders. Risk signals are published publicly to reduce information asymmetry, never sold to the already-advantaged side of the market (`research/sellers-market.md`).
8. **Parallel Damage-Reporting Pipeline**: No competing loss-and-damage capture, official acknowledgement flows or evacuation tooling. Loss-and-damage data already flows CCDM → DCDM → PCDM → NCDM through KoBoToolbox and WFP PRISM; an unapproved parallel record creates conflicting numbers (`research/gov-workflow.md`).

### 2.4 Functional requirements matrix

| Requirement ID | Name                                                                | Priority | Actor                          | Input Contract                                                                                                                                       | Expected State Change / Output                                                                                                                                                                                                                                            |
| -------------- | ------------------------------------------------------------------- | -------- | ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| FR-01          | Autonomous Telemetry Polling                                        | P0       | System                         | Scheduled cron trigger (every 15 mins)                                                                                                               | Ingests live water levels, rain, and stage thresholds from 11 Cambodian MRC stations with pre-classification QC, 7-day rolling failover offsets, and 72-hour cache fallback                                                                                               |
| FR-02          | Multi-Source Weather & Flood Forecasting                            | P0       | System                         | Commune coordinates and gauge discharge cells                                                                                                        | Pulls Open-Meteo 10-day precipitation, deep soil moisture, and WeatherNext 3/ECMWF IFS/GFS ensembles; fuses 7–14 day GloFAS v4 and Google Flood Hub river forecasts                                                                                                       |
| FR-03          | Spatial Inundation Classification                                   | P0       | System                         | Water rise rate, 7–14 day forecasts, calibrated thresholds, and MEF elevation gazetteer                                                              | Scores all 1,661/1,661 MEF communes into `NORMAL`, `ADVISORY`, `WARNING`, or `DANGER` with coastal/80 km watershed gating and 7-day forecast tiers                                                                                                                        |
| FR-04          | Multi-Crop & Stage-Aware Agronomic Directives                       | P0       | System                         | Risk tier + forecast rain/soil moisture + multi-day outlook + stored crop type (`RICE`, `VEGETABLES`, `LIVESTOCK`) and rice stage (or planting date) | Generates ordered Khmer/English directives: Emergency Harvest, Fertilizer Hold, Sluice Prep, `ADVISORY` watch actions, and 3–14 day flood preparation                                                                                                                     |
| FR-05          | Gemini Pure-Khmer Vernacular Synthesis                              | P1       | System                         | Technical risk and agronomic parameters                                                                                                              | Produces structured Markdown bulletins, safe Telegram HTML broadcasts with commune deeplinks, and cached (`v5`) 100% pure-Khmer ~15–20 s MP3 voice notes                                                                                                                  |
| FR-06          | Telegram Bot Location Interaction                                   | P1       | PER-002                        | Telegram user shares GPS location pin                                                                                                                | Resolves nearest commune, returns risk badge with forecast/confidence, directive card, and playable voice note within 3.0s; prompts for crop type/stage and optional planting date when unset                                                                             |
| FR-07          | Autonomous Sentinel Background Patrol                               | P0       | Sentinel Agent                 | 15-minute background patrol trigger                                                                                                                  | Runs single-flight locked patrol over all 1,661 scorable communes; groups alerts by `(crop_type, crop_stage)`, enforces 6-hour debounce with strict-escalation bypass, pre-warms top 15 Khmer audio notes, retries 429s, prunes dead chats, and queues watch runs         |
| FR-08          | Conversational ReAct Advisor Agent                                  | P1       | Officials, extension advisors  | Natural language text or voice query in web or Telegram                                                                                              | Google ADK / native ReAct loop invokes domain tools dynamically (telemetry, search, evidence, risk, multi-crop directives, voice, draft, publish) with model-rotation fallback                                                                                            |
| FR-09          | Commune Subscription & Planting-Date Management                     | P1       | User, Chief                    | Telegram `/subscribe <commune>` or inline button click                                                                                               | Records chat ID to commune binding with `crop_type`, `crop_stage`, and optional `planting_date`; sends weekly stage-advance reminders (`/api/v1/digest/stage-advance`)                                                                                                    |
| FR-10          | Officials' Coordination Console                                     | P1       | PER-001, PER-003, public       | Web browser (Next.js 14 PWA on Firebase Hosting)                                                                                                     | Renders Google Maps basin risk map with low-zoom elevated clustering, 7–14 day hydrographs with P25–P75 bands and rain bars, paginated commune risk register, printable status summary, formula-safe filtered CSV export, alert dispatch log, and playable Khmer bulletin |
| FR-11          | Deterministic Verification & Confidence Layer                       | P1       | Public, PER-001, PER-004       | Commune code (`GET /api/v1/communes/{code}/evidence`)                                                                                                | Returns reading source and freshness, 4-check QC block, multi-source cross-checks (rainfall, upstream, GloFAS, weather ensemble, Flood Hub), a 0–100 6-factor confidence score, 5-step bilingual evidence chain, and limitations notice with no LLM in any verdict        |
| FR-12          | Ground-Truth Field Reporting & Calibration Loop                     | P1       | PER-001, PER-004, relay people | Telegram `/report` or `POST /api/v1/communes/{code}/reports`; `/api/v1/analytics/*`                                                                  | Records `water_reached` / `no_water` / `other` reports (rate-limited, bounded), lists them across web and bot, exports to BigQuery, and supports per-commune threshold calibration and Sentinel-1 SAR verification                                                        |
| FR-13          | Officer Assistant & Watch Inbox (agentic, signed-in, voice-enabled) | P1       | PER-001, PER-004               | `/{locale}/assistant`; `/officer/login`, `/advisor`, `/advisor/transcribe`, `/watch/runs/*`; Telegram `/watch`                                       | Traced agentic chat + watch-officer approval inbox; supports HMAC passcode sessions and Firebase Auth (`officer`/`admin` claims or `OFFICER_ALLOWED_EMAILS`), server-side Khmer/English voice transcription, atomic publish locking, and per-IP rate limiting             |
| FR-14          | Bilingual Daily Digest                                              | P1       | System, public                 | Admin-guarded `POST /api/v1/digest/send`; bot `/digest`                                                                                              | Posts a Khmer-first bilingual digest (tier counts, top elevated communes with lead times, 7-day outlooks, confidence, stale-telemetry line, commune deeplinks) to the public Telegram channel or bot DM                                                                   |
| FR-15          | Khmer-First Bilingual Web & Commune Page                            | P1       | Public, relay people           | `/{locale}/commune?code=XXXXXX` (`km` default, `en` toggle)                                                                                          | Renders shareable commune page with one-tap Khmer voice player, crop-stage chips (synced to `?stage=`), evidence panel, station hydrograph, satellite flood view, field reports, and officer force-regenerate                                                             |
| FR-16          | Commune Satellite Flood Inspector (Earth Engine)                    | P1       | Public, PER-001, PER-004       | `GET /api/v1/communes/{code}/satellite`                                                                                                              | Clips Sentinel-1 SAR flood extent, Google Dynamic World 10m water probability, and Sentinel-2 true-color imagery to the commune polygon with flooded-area statistics and opacity/basemap controls                                                                         |
| FR-17          | Rural 3G PWA Offline Resilience                                     | P1       | Public, PER-001, relay people  | Service worker (`public/sw.js` v3) + `OfflineBanner`                                                                                                 | Precaches localized app shells (including `/assistant`), caches bounded API reads and Khmer MP3s, omits `GET` preflight headers, enforces `AbortController` timeouts, adapts to `Save-Data`, and falls back to local cached commune search                                |

### 2.5 Acceptance criteria (Gherkin scenarios)

#### AC-01: Location Pin Shared with High Flood Risk

```gherkin
Scenario: Farmer sends GPS location in flood-threatened commune
  Given an authenticated Telegram user in Koh Thom district, Kandal
  And the Prek Kdam river gauge rate-of-rise exceeds 0.08 m/hr
  When the user sends their GPS location pin to "@MekongPulseBot"
  Then the system MUST return a risk card within 3000ms
  And the risk tier MUST be marked "🟠 WARNING" or "🔴 DANGER"
  And the card MUST contain a stage-specific agronomic directive
  And if no crop-stage profile is stored, the bot MUST ask for the stage once and persist it with the subscription
  And the bot MUST attach a playable spoken Khmer audio voice note (MP3 format)
```

#### AC-02: Normal River Conditions Query

```gherkin
Scenario: Farmer queries commune during safe dry period
  Given an active Telegram session in Moung Ruessei, Battambang
  And river levels are > 2.0 meters below alarm stage
  When the user selects their commune from the menu
  Then the bot MUST return status "🟢 NORMAL"
  And the advisory MUST confirm normal farming activities are safe to proceed
  And the response time MUST be under 2000ms
```

#### AC-03: Autonomous Sentinel Background Alert Dispatch

```gherkin
Scenario: Sentinel detects river pulse escalation during 15-minute patrol
  Given the background Sentinel agent runs its 15-minute scheduled patrol
  And commune "080404" (Kaoh Thum Ka) escalates from "🟡 ADVISORY" to "🟠 WARNING"
  And the last alert sent to commune "080404" was over 6 hours ago
  When the Sentinel agent evaluates the state transition
  Then it MUST autonomously synthesize a spoken Khmer voice alert via Gemini
  And it MUST push the alert card and voice note to all Telegram users subscribed to "080404"
  And it MUST post the warning bulletin to the public Telegram broadcast channel
  And it MUST log the dispatch run and recipient count in PostgreSQL "sentinel_alerts"
```

#### AC-04: Conversational ReAct Tool-Calling Turn

```gherkin
Scenario: User asks open-ended counterfactual question to ReAct agent
  Given an active chat with "@MekongPulseBot"
  When the user asks "If water rises 25cm tonight in Peam Chor, will my ripening rice flood?"
  Then the Google ADK ReAct agent MUST call the "get_station_telemetry" tool
  And it MUST call the "evaluate_crop_directive" tool with crop_stage "RIPENING"
  And it MUST reason over the simulated hydraulic delta
  And it MUST reply in natural conversational Khmer or English with exact lead times and harvest advice
```

#### AC-05: Heavy Rain with Fertilizer Hold Directive

```gherkin
Scenario: 48-hour rainfall forecast triggers fertilizer suspension
  Given a commune in Tillering rice growth stage (45 days post-planting)
  And Open-Meteo forecasts > 60mm rainfall over the next 48 hours
  And soil moisture saturation is > 85%
  When the agronomic decision engine evaluates the daily forecast
  Then the system MUST trigger directive "HOLD_CHEMICAL_FERTILIZER"
  And the advice text MUST explicitly state that chemical applications will be washed away
  And the stage MUST come from the farmer's stored profile, not asked again per alert
```

#### AC-06: Upstream Station Telemetry Outage Fallback

```gherkin
Scenario: Primary MRC station endpoint returns HTTP 500 error
  Given the MRC station "020102" is temporarily unreachable
  When the telemetry ingestion agent attempts its scheduled poll
  Then the system MUST NOT crash or fail the entire ingestion run
  And the system MUST seamlessly fall back to adjacent station "033401"
  And the system MUST log a telemetry warning in Firestore
```

#### AC-07: Crop-Stage Onboarding Asked Once (Bot Flow)

```gherkin
Scenario: Farmer subscribes without a stored crop stage
  Given a Telegram user subscribing to a commune with no stored crop stage
  When the bot confirms the subscription
  Then it MUST ask for the rice stage once using Khmer inline options
  And it MUST store the answer on the subscription
  And later alerts and the ReAct advisor MUST reuse the stored stage without asking again
  And `/crop <commune>` (or the change-stage button) MUST update the stored stage
```

#### AC-08: Officials' Console Serves Coordination Without Farmer Input

```gherkin
Scenario: Commune chief and district officer coordinate from the web console
  Given a commune chief in Koh Thom district and a district disaster officer
  When either opens the web console during an escalation to WARNING
  Then the console MUST render the basin risk map, station hydrographs, commune risk register, printable status summary, CSV export, and alert dispatch log, read-only
  And it MUST NOT prompt for a crop stage or any per-farmer data
  And the commune's Khmer voice bulletin MUST be playable for loudspeaker sharing
```

#### AC-09: Evidence Behind a Commune Warning Is Deterministic

```gherkin
Scenario: Official opens the evidence behind a commune warning
  Given a commune at ADVISORY or above with a stored station series
  When the commune's evidence payload is requested
  Then the response MUST include the station reading source and age, the 4-check QC block, both heuristic cross-checks, a confidence label with stable reason ids, the 5-step bilingual evidence chain, and the limitations notice
  And no LLM MUST be involved in producing any QC verdict or confidence label
  And a check that cannot run MUST be reported as "unavailable" rather than guessed
```

#### AC-10: Ground-Truth Report Filed from Telegram

```gherkin
Scenario: Relay person files a ground-truth report from Telegram
  Given a Telegram user with a subscribed commune
  When they send /report, choose the commune, and answer "water reached" / "no water" / "other"
  Then the report MUST be stored with the reporter label and source "telegram"
  And officials MUST see it in the commune's report list on the console and the commune page
  And the same report MUST be filable via POST /api/v1/communes/{code}/reports with source "web"
```

#### AC-11: Publish Action Requires Officer Sign-In

```gherkin
Scenario: Officer publishes a status update through the assistant
  Given the officer assistant page or Telegram
  When an officer asks it to draft a status update for a set of communes
  Then the assistant MUST return a deterministic bilingual draft built from stored risk rows only
  And publishing MUST require a valid officer session obtained from POST /api/v1/officer/login (passcode → 12 h signed session); scripts MAY instead use the legacy X-Officer-Token admin header
  And without a session the publish action MUST return "denied" or "unavailable" and nothing MUST be posted
  And with a session the post MUST appear on the public broadcast channel and its status MUST be reported back
```

#### AC-12: Daily Digest Reaches the Broadcast Channel

```gherkin
Scenario: Daily digest is posted and readable
  Given telemetry for the day has been synced
  When the admin-guarded digest trigger runs, or a user sends /digest to the bot
  Then the public channel MUST receive the Khmer digest followed by the English digest
  And the digest MUST contain tier counts, elevated communes with lead times where present, a stale-telemetry line when any station is degraded, and the dashboard link
  And with Telegram not configured the endpoint MUST return "unavailable" instead of failing the run
```

#### AC-13: Commune Page Plays Aloud for Relay Playback

```gherkin
Scenario: Relay person plays the commune page aloud
  Given the public commune page at /{locale}/commune?code=XXXXXX
  When it loads on a shared phone
  Then a one-tap Listen control MUST play the Khmer voice bulletin for the selected rice stage
  And if audio is unavailable (null), the page MUST show the Khmer text bulletin instead of a broken player
  And the page MUST show the evidence summary and the commune's field reports, and offer a share action
```

#### AC-14: Spoken Khmer Question Is Transcribed

```gherkin
Scenario: Officer speaks a question on the assistant page
  Given a browser with microphone access on /{locale}/assistant
  When the officer records a Khmer question (up to 60 s) and stops
  Then the clip MUST be sent to POST /api/v1/advisor/transcribe and the returned Khmer text MUST be placed in the composer for review before sending
  And a denied microphone, an oversized clip, or an unavailable transcription service MUST surface friendly bilingual guidance without breaking the chat
  And cancelling a recording MUST discard it without calling the API
```

### 2.6 Edge cases and boundary conditions

- **Upstream Telemetry Outage**: If a specific MRC river station endpoint goes offline or times out, the ingestion service falls back to the nearest adjacent station with an empirical hydrologic correction factor.
- **Extreme Local Cloudburst with Low River Level**: When local rainfall is severe (>80mm/24h) but the river mainstream is calm, the system classifies the risk as `🟡 ADVISORY (LOCAL_FLASH_FLOOD)` rather than river overflow.
- **Low-Bandwidth Mobile Network**: If Telegram voice audio download fails or times out, the client automatically falls back to lightweight raw text and unicode risk indicators.
- **Farmer With No Stored Crop Stage**: The engine evaluates with the commune season default (ripening posture, harvest-protective per INV-03), and the bot asks for the stage once on the next interaction; the answer persists with the subscription. A month-aware default is Phase 2.
- **TTS Quota Exhausted**: When voice synthesis is unavailable (quota, safety block, transient API error), assessments and the commune page return the text bulletin with a null audio field; the listener path degrades to text and no request fails.
- **Evidence With a Short Series**: QC checks that cannot run on the available window report "unavailable" and contribute no confidence reason; the confidence label records only checks that actually ran, and the evidence chain still states the reading's source and age.

---

## 3. Software Requirements Specification (SRS)

### 3.1 System invariants

These invariants are immutable system rules. The implementation MUST NOT violate them under any operating condition:

1. **INV-01 (Hydrological Grounding)**: All flood risk levels and arrival time estimates MUST be grounded in verified external telemetry (MRC gauge heights or Open-Meteo precipitation). The system MUST NOT fabricate or hallucinate water elevations.
2. **INV-02 (Fail-Safe Telemetry Fallback)**: A network failure or HTTP 5xx error from an upstream telemetry endpoint MUST NOT crash the background worker. The system MUST fall back to adjacent basin stations or previous cached readings with explicit staleness timestamps.
3. **INV-03 (Agronomic Safety Primacy)**: Under conflicting risk signals, the agronomic recommendation engine MUST default to the conservative posture protecting human life and harvest capital (e.g., recommend harvest acceleration if risk is ambiguous).
4. **INV-04 (Zero-Hardware Dependency)**: The architecture MUST operate 100% on software-only cloud infrastructure without requiring physical river instrumentation.

### 3.2 External interface requirements

- **User Interfaces**:
  - Interactive Telegram Bot interface supporting inline keyboard navigation, location sharing, direct audio note streaming, multi-crop and planting-date subscriptions, the ground-truth `/report` flow, `/digest`, and `/watch` one-tap officer approval. The bot is the only place farmer crop profiles are collected; it serves relay people and officials as a broadcast/fan-out surface.
  - Responsive web console PWA for officials and the public, read-only: Google Maps basin risk map with switchable Light, Streets, and Terrain styles, low-zoom elevated clustering, and tappable communes; 7–14 day station hydrographs with P25–P75 forecast bands and rain bars; paginated commune risk register with formula-safe CSV export; Khmer voice bulletin playback; deterministic 0–100 confidence and evidence panel; offline `v3` service-worker caching and banner. The officer assistant and watch inbox live on `/{locale}/assistant` (draft → publish after passcode or Firebase Auth sign-in, typed or spoken Khmer/English).
  - Public commune page (`/{locale}/commune?code=XXXXXX`, Khmer default with an English toggle): one-tap voice bulletin with text fallback when audio is null, crop-stage chips, evidence summary, station hydrograph, Google Earth Engine satellite flood inspector (Sentinel-1 SAR, Dynamic World, Sentinel-2), field reports, and share — designed for a relay person to open and play aloud.
- **Hardware Interfaces**: Google Cloud Run serverless execution container (2 vCPU, 2 GiB RAM, Generation 2 environment).
- **Software Interfaces**:
  - Mekong River Commission Telemetry API: `https://api.mrcmekong.org/api/v1/time-series/telemetry/recent/measurement/{stationId}` (11 Cambodian stations).
  - Open-Meteo Weather, Ensemble, and Flood (GloFAS v4) APIs: 10-day precipitation, deep soil moisture, WeatherNext 3 / ECMWF IFS / GFS ensembles, and 14-day river discharge ensembles.
  - Google Flood Hub v1 API: riverine forecast severity and lead-time fusion.
  - Google Earth Engine API: Sentinel-1 GRD SAR flood extent, Dynamic World V1 water probability, and Sentinel-2 Harmonized optical tiles clipped per commune.
  - MEF Administrative Gazetteer: JSON/GeoJSON repository containing coordinates, boundaries, and Copernicus DEM elevations for all 1,661 Cambodian communes.
  - Telegram Bot API: Webhook and polling handlers for `@MekongPulseBot`.
  - Google Gemini 3 Flash family on Vertex AI / API key path: `gemini-3.8-flash` (with model-rotation fallback chain) for advisor reasoning and STT, `gemini-3.8-flash-lite-tts` for 24 kHz spoken Khmer voice synthesis.

### 3.3 Non-functional requirements (NFRs)

| NFR ID | Category     | Metric Target                                                  | Verification Method                                      |
| ------ | ------------ | -------------------------------------------------------------- | -------------------------------------------------------- |
| NFR-01 | Latency      | p95 < 3,000ms for Telegram bot location query response         | Simulated webhook load tests via Locust                  |
| NFR-02 | Reliability  | Ingestion success rate >= 99.5% with adjacent-station fallback | Automated unit tests simulating station HTTP 500 outages |
| NFR-03 | Availability | >= 99.9% uptime on Google Cloud Run                            | Synthetic Google Cloud Monitoring probes                 |
| NFR-04 | Cost         | Marginal cost < $0.002 per commune alert dispatch              | Cloud billing telemetry over 5,000 simulated dispatches  |

### 3.4 Delivery tiers (Scope Hammering)

- **Tier 1 (Walking Skeleton / Hackathon MVP)**: Live MRC API polling for Prek Kdam and Chaktomuk stations; spatial elevation lookup for top 10 flood-prone communes in Kandal and Kampong Cham; Telegram bot responding to location pins with text risk card and agronomic advice; Cloud Run deployment with health probe.
- **Tier 2 (Target Competition Scope)**: Full 1,661 commune MEF gazetteer integration (all 1,661 scorable); spoken pure-Khmer voice note audio generation via Gemini TTS; Next.js web console PWA with an interactive Google Maps basin map, Earth Engine commune satellite flood inspector, and switchable basemaps; 15-minute patrol and telemetry scheduling.
- **Tier 3 (Delivered & Remaining Roadmap)**: Shipped through v0.24.0: printable basin status summary, formula-safe filtered CSV export, alert dispatch log, deterministic evidence/verification layer with 0–100 6-factor confidence (FR-11), ground-truth field reporting plus BigQuery calibration and Sentinel-1 SAR verification (FR-12), dedicated officer assistant and watch-officer approval inbox with HMAC passcode / Firebase Auth sign-in and Khmer STT (FR-13), bilingual daily digest (FR-14), Khmer-first bilingual commune page (FR-15), 11-station Cambodian MRC roster with coastal/80 km watershed gating and rolling failover, 7–14 day multi-source forecasts (GloFAS v4, Google Flood Hub, Open-Meteo ensembles), multi-crop agronomy (`RICE`, `VEGETABLES`, `LIVESTOCK`) with planting-date onboarding and weekly stage-advance reminders, Google Earth Engine satellite flood view (FR-16), and rural 3G PWA offline caching (FR-17). Remaining: SitRep household, hectare, casualty and evacuation fields (needs an official data partner) and commune subscriber coverage as aggregate counts only (ranked #3 in `research/features-scan.md` §2). Public harvest-urgency layer (commune × ripening stage × 36–72h risk window) published to the broadcast channel and console — public signal, never a buyer feed. Upstream→downstream crest-arrival lag display (ranked #5). Photo-attached field reports and crowdsourced community dike-breach reporting with a named validation partner (ranked #2). Social-media posting (Facebook) for the digest and bulletins (`research/farmer-reach.md` §1–2). Anticipatory-action readiness/activation triggers with a partner webhook (ranked #6). Post-flood recovery directives (ranked #8). Subscription into official NCDM cell-broadcast dissemination once the standard lands. EWS1294-ready CAP export of officer-approved bulletins (§1.7.1). Anticipatory-action and parametric-insurance trigger feed (§1.6); no credit-scoring product for lenders. Rationale and sources: `research/features-scan.md`, `research/gov-workflow.md`, `research/sellers-market.md`, `research/farmer-reach.md`.

---

## 4. User Personas & Journey Maps

### 4.1 User personas (attribute schema)

#### Persona 1: PER-001 (Commune Chief / CDMC Chair)

```yaml
persona_id: PER-001
role_name: Commune Chief (Mekhum) & CDMC Chair
demographics:
  name: Dara Meas
  age: 54
  location: Kaoh Thum Ka commune (080404), Koh Thom district, Kandal Province (Bassac River Basin)
  responsibility: 7 villages, 4,200 residents, 1,800 ha cultivated paddy
technical_proficiency: Medium
device_profile: Smartphone (OPPO Reno, 1080p, 4G Data)
primary_interfaces:
  - "Telegram Groups (District & Commune Administration)"
  - "Web console (read-only, for situational awareness and verification)"
  - "Officer assistant (dedicated web page and Telegram) — evidence checks, status drafting, typed or spoken Khmer input, and publishing after sign-in"
rbac_permissions:
  - "alerts:forward"
  - "commune:status:read"
  - "commune:status:publish (officer session)"
jobs_to_be_done:
  - "Receive 48-hour advance notice before upstream Bassac river waters overtop village levees."
  - "Verify a warning against its evidence chain and field reports before forwarding it."
  - "Forward verified audio flood alerts directly to village chiefs and loudspeaker operators, played from the bot or the console."
  - "Draft and publish bilingual status updates to the public channel from the officer assistant."
  - "Coordinate combine harvesters to prioritize low-lying agricultural zones."
pain_points:
  - "Provincial weather bulletins are text-heavy PDFs with no local flood arrival times."
  - "Farmers panic and sell unripe crops prematurely on false word-of-mouth rumors."
```

#### Persona 2: PER-002 (Smallholder Rice Farmer)

```yaml
persona_id: PER-002
role_name: Smallholder Rice Farmer
demographics:
  name: Bopha Sok
  age: 38
  location: Kaoh Sampov commune (140605), Peam Chor district, Prey Veng Province
  holding_size: 1.5 hectares (wet-season Phka Rumduol jasmine paddy; national average holding is 1.7 ha, Census 2023)
technical_proficiency: Low
literacy: Low text literacy; heavily prefers audio voice messages
device_profile: Low-cost Android Smartphone (Xiaomi Redmi 9A, 720p, 3G/4G Data)
primary_interfaces:
  - "Spoken Khmer voice bulletins relayed by people she trusts (commune chief, extension officer, co-op staff, family), played over loudspeakers or shared phones"
  - "The Khmer-first commune page, opened and played aloud by a relay person"
excluded_interfaces:
  - "Direct app installs, accounts, or text chat — most surveyed farmers cannot install new apps, and fact-checking is the weakest measured competence (`research/farmer-reach.md` §4)"
rbac_permissions:
  - "alerts:receive"
  - "location:query"
  - "profile:crop_stage:write"
  - "reports:file (via relay person)"
jobs_to_be_done:
  - "Hear a clear spoken Khmer voice note — forwarded by her commune chief or played on the co-op phone — advising whether to harvest early or hold fertilizer."
  - "Know whether water is coming to her field, by location pin or commune lookup someone she trusts runs in the bot."
  - "Have her rice stage set once per season so every forwarded alert and the commune page match her field."
  - "Protect her $4,700 microfinance loan investment from sudden submersion."
pain_points:
  - "Cannot read complex technical hydrographs or French/English scientific bulletins."
  - "Suffered total crop loss in 2022 due to an unannounced overnight flood."
```

#### Persona 3: PER-003 (Anticipatory-Action Programme Officer)

```yaml
persona_id: PER-003
role_name: Anticipatory-Action Programme Officer (NGO / UN agency)
demographics:
  name: Sovann Rath
  age: 31
  location: Phnom Penh country office, covering Prey Veng and Kandal
  portfolio: Pre-agreed cash and early-action plan for flood-prone communes
technical_proficiency: High
device_profile: Laptop (Chrome, office Wi-Fi) and smartphone (Telegram)
primary_interfaces:
  - "Public basin risk map and commune risk register (read-only)"
  - "Commune evidence view and the trigger feed (roadmap)"
rbac_permissions:
  - "communes:risk_map:read"
jobs_to_be_done:
  - "Know, with evidence, when a pre-agreed readiness or activation trigger is met for a named commune."
  - "Show a donor or auditor why a trigger fired: the gauge reading, the rule, the officer approval."
pain_points:
  - "Triggers today sit at basin or station level, not commune level."
  - "No crop-stage context when deciding whether early harvest support is useful."
notes: "Replaces the earlier microfinance credit-officer persona. MekongPulse does not provide credit-risk scoring to lenders."
```

#### Persona 4: PER-004 (Extension Advisor / Co-op Agri-Support Officer)

```yaml
persona_id: PER-004
role_name: Extension Advisor / Co-op Agri-Support Officer
demographics:
  name: Chanthou Pich
  age: 29
  location: District agriculture office, Prey Veng Province
  portfolio: ~400 farming households across 6 communes
technical_proficiency: High
device_profile: Laptop (web console) and smartphone (Telegram)
primary_interfaces:
  - "Officer assistant (dedicated web page and Telegram) — evidence checks, status drafting, channel publishing"
  - "Public commune page for member playout and field-report follow-up"
rbac_permissions:
  - "commune:status:read"
  - "commune:status:publish (officer session)"
  - "reports:read:all"
jobs_to_be_done:
  - "Verify a warning against the station evidence and QC state before advising members."
  - "Draft and publish plain-language bilingual updates without inventing readings."
  - "Collect ground-truth water-reached reports from member communes after an event."
```

### 4.2 End-to-end journey map matrix

Two tracks share one engine. Farmer-reach (JRN-03..07) is relay-mediated: the bot and the commune page carry the Khmer audio, and relay people forward or play it (`research/farmer-reach.md` §7). The official track (JRN-08..09) uses the read-only web console; the verification and officer flows (JRN-10..13) add the evidence layer, ground-truth reports, the officer assistant, and the digest. No farmer data is collected on the console, and no crop-stage prompt exists outside the bot.

| Step ID | User Phase       | Actor                | Action                                                                                       | Touchpoint / Route                                         | Expected State Change                                                                                 | Failure Recovery Path                                                                                                                                                                |
| ------- | ---------------- | -------------------- | -------------------------------------------------------------------------------------------- | ---------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| JRN-01  | Ingestion        | System               | Scheduled cron pulls 15-min telemetry from MRC stations                                      | `GET api.mrcmekong.org`                                    | Hydro time-series updated in Firestore                                                                | Falls back to adjacent station if 500 error                                                                                                                                          |
| JRN-02  | Evaluation       | System               | Spatial reasoner correlates rise velocity with MEF elevation                                 | Spatial Reasoner                                           | Commune risk tier updated (`WARNING`)                                                                 | Uses conservative elevation buffer if data missing                                                                                                                                   |
| JRN-03  | Query            | PER-002              | Sends live GPS location pin in Telegram                                                      | `@MekongPulseBot`                                          | Nearest commune resolved (e.g. `140605`)                                                              | Prompts text search if GPS pin is out of Cambodia                                                                                                                                    |
| JRN-04  | Stage onboarding | PER-002              | Picks her rice stage from Khmer inline buttons, once per season                              | `@MekongPulseBot` (inline keyboard)                        | Stage stored on the commune subscription                                                              | Unanswered: commune default (ripening) applies and the bot asks once more on the next interaction                                                                                    |
| JRN-05  | Directives       | System               | Engine combines risk tier, forecast rain, and the stored stage                               | Agri-Advisor                                               | Directs emergency harvest (ripening) or fertilizer hold (tillering/vegetative, heavy rain)            | Defaults to protective harvest advice (INV-03)                                                                                                                                       |
| JRN-06  | Dispatch         | System               | Gemini synthesizes the text card and Khmer voice note                                        | Telegram Webhook                                           | Sends risk badge, directive, and audio note                                                           | Sends raw text card if audio synthesis times out                                                                                                                                     |
| JRN-07  | Listening        | PER-002              | Taps play on the 30–60s spoken Khmer voice note                                              | Telegram Audio Player                                      | Farmer hears the harvest or fertilizer directive in Khmer                                             | Replay available; bot text fallback while audio loads                                                                                                                                |
| JRN-08  | Mobilization     | PER-001              | Verifies the escalation on the console, then plays the bulletin over the village loudspeaker | Web console + Loudspeaker Station                          | Community mobilizes combine harvesters                                                                | Telegram group announcement backup                                                                                                                                                   |
| JRN-09  | Coordination     | PER-001, PER-003     | Reviews escalating communes, station evidence, and ground-truth field reports                | Web console (`/`, read-only)                               | Risk map, 7–14 day hydrographs, and risk register rendered                                            | Google Maps basin map switches between Byte Lab Light, Streets, and Terrain styles (defaulting to Light under `Save-Data`) and falls back cleanly when offline or missing an API key |
| JRN-10  | Verification     | PER-001, PER-004     | Opens the evidence behind an escalation (QC, confidence, chain, limitations)                 | Evidence panel / `/{locale}/commune?code=…`                | Warning accepted, amended with a field report, or held back                                           | Checks that did not run show "unavailable"; confidence reasons name what actually held                                                                                               |
| JRN-11  | Ground truth     | Relay person         | Files "did water reach the fields?" via `/report` or the web form                            | `@MekongPulseBot` / `POST /api/v1/communes/{code}/reports` | Report stored with reporter label and source; visible to officials on the console and commune page    | Unreachable API → clear error, report retriable; no partial record                                                                                                                   |
| JRN-12  | Officer action   | PER-001, PER-004     | Asks the assistant to draft, then to publish, a status update                                | Officer assistant page (signed in); Telegram for drafts    | Bilingual draft returned from stored rows; publish posts to the public channel with its status traced | No officer session → drafts stay private, publish returns "denied"                                                                                                                   |
| JRN-13  | Broadcast        | System, relay people | Digest posts to the channel; relay people follow the commune link and play it aloud          | Public Telegram channel / commune page                     | Tier picture and commune detail reach the relay layer                                                 | Telegram not configured → digest returns "unavailable"; the page still loads                                                                                                         |

---

## 5. Google Cloud AI Builder Cup 2026 alignment

MekongPulse is submitted to the Google Cloud AI Builder Cup 2026 (JAPAC region) under the **Sustainability & Social Impact** theme. The official theme definition is an "AI-powered solution that addresses a meaningful environmental or societal challenge" through "improving resource efficiency, increasing accessibility, strengthening resilience, supporting communities, or enabling more informed and sustainable decision-making." MekongPulse maps to all five: resilience (anticipatory flood warning for communes), accessibility (spoken Khmer for low-literacy users), resource efficiency (fertilizer not washed away, harvest saved before the crest), communities (commune-level coverage and loudspeaker broadcasting), and informed decisions (stage-aware directives for farmers, station evidence for officials).

### 5.1 Judging rubric mapping

| Criterion (weight)                            | MekongPulse evidence                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| --------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Technical Merit & Gen AI Implementation (40%) | Autonomous multi-agent pipeline (ingestion, spatial reasoner, agronomic engine, sentinel patrol, ADK ReAct advisor with the officer assistant's traced tool calls and officer-gated channel actions); Gemini 3 Flash load-bearing in bulletin polish and TTS voice synthesis while QC, evidence, and confidence stay deterministic by design (no LLM in the trust path); deterministic validation bound by the four system invariants; live demo on Firebase Hosting with a self-hosted API (a Cloud Run deploy path exists but is not in use); 15-minute host cron; Gemini also listens (Khmer voice questions), speaks (Khmer voice replies) and reads Sentinel-1 imagery as a second opinion. |
| Problem Alignment & Impact (25%)              | Named beneficiaries: a 30-commune pilot reaching about 10,000 households (about 17,000 ha) through relay people, at about US$0.04 of technology cost per household per season (§1.7, every assumption stated); cited flood losses; fits EWS1294 as a content layer (§1.7.1); backtest harness and eval set ready, results pending; public signal for traders, officials and journalists without selling anyone a timing advantage.                                                                                                                                                                                                                                                               |
| Innovation & Creativity (25%)                 | The hazard × stage × spoken Khmer combination, sourced as a market gap: Flood Hub and MRC stop at the hazard, Rice Crop Manager/RiceAdvice stop at agronomy with no hazard trigger, and no surveyed product delivers agronomic instructions as spoken Khmer.                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| User Experience & Solution Design (10%)       | Voice-first, relay-mediated delivery (pure-Khmer voice notes and a one-tap commune page for playout); read-only officials' console PWA with an interactive Google Maps basin map, Earth Engine commune satellite flood inspector, 7–14 day forecast hydrographs, and the officer assistant + watch inbox (draft → publish, collapsible tool trace); rural 3G service-worker caching, `Save-Data` basemaps, and offline search fallback; Khmer-first labels throughout with an English toggle; staged fallbacks when audio or telemetry fails.                                                                                                                                                    |

### 5.2 Submission constraints checklist

- Live URL on Google Cloud Run or Firebase Hosting; no third-party cloud in the submitted path.
- Demo video ≤ 3:00 minutes (official documents conflict between "3" and "3–4" minutes; submit under 3).
- Public GitHub repository with fresh in-window code.
- English PDF deck covering problem, impact, feasibility, and scalability.
- Google AI requirement: Gemini family in both the text and voice paths.

Evidence pack for the deck: `research/competition.md` (rules, rubric and themes from primary sources), `research/landscape.md` (competitive gap and farmer-channel evidence), `research/cambodia-context.md` (fact-check of the report's figures), `research/features-scan.md` (comparable systems and candidate features), `research/farmer-reach.md` (channels, digital competence, and the relay-mediated design), `research/sellers-market.md` (paddy-market evidence and the public-signal design constraint), `research/gov-workflow.md` (NCDM reporting chain and officials' console roadmap).

Deployment note: the console runs on Firebase Hosting; the API runs the same container image the Cloud Run deploy script ships (`projects/scripts/deploy_gcp.sh`), currently also operated self-hosted for the demo, so the submitted path can be served entirely from GCP by enabling billing and running the deploy script once.
