# Q&A prep

Rules for answering: lead with the direct answer in one sentence, give one fact, stop. If we have not measured something, say so first. Every number here is in `../../docs/evidence/facts.md`. Lines marked **[confirm]** need a team member to check before 4 Dec.

### 1. "Your map shows Danger/Warning in the dry season. Is it broken?"

Yes, early dry-season Danger was a real false alarm, and we found and fixed it ourselves. One rule compared river surface with a coarse 90 m commune elevation point, flagging 8 communes on 1 Dec; our merged `1.5 m` elevation gate dropped dry-season Danger to **0** (and cut all 25 false escalations in the November replay). If you see dry-season **Warning** communes today (e.g. 157 on 3 Dec), open the drivers panel: that is the rapid-rise rate rule (`>= 0.08 m/hr`) firing on **Koh Khel (`033402`, `+0.0996 m/hr`)** while the gauge still sits `4.5 m` below alarm (`3.39 m` vs. `7.9 m`).

### 2. "What is your hit rate? Did you backtest it?"

Yes, against Sentinel-1 SAR flood ground truth for the 2026 wet season (`1,157` replayed communes, `369` SAR-flooded, `14`-day lead window, merged `1.5 m` elevation gate). At **DANGER+**, **94 of 100** escalated communes actually flooded on Sentinel-1 (**6.0% false-alarm ratio**, **0.8% false-alarm rate**, **10.0-day median lead**), with **45 of 369 (12.2%)** warned inside the 14-day pre-flood window (the remaining 49 were flagged after SAR already showed water). We will not claim rain closes that recall gap: replaying Open-Meteo Historical Archive rain and soil moisture with zero rule changes only nudges `WARNING+` recall from `12.2%` to `13.3%` (raising `WARNING+` FAR from `36.5%` to `53.0%`) and leaves `DANGER+` unchanged at `12.2%` / `6.0%` FAR. Most missed floods sit on western tributaries outside the 7 MRC mainstream gauges or start as early paddy ponding before the mainstream rises; we still want NCDM's affected-commune list as a human-impact cross-check.

### 3. "Why not just use EWS1294?"

We do. EWS1294 owns the call, the loudspeaker and the radio, and it reaches about 190,000 registered users. It does not carry crop advice, and officials write each message from river levels by hand. We give the provincial officer a ready Khmer bulletin and voice note for a named commune. A proposed export in the alert format EWS1294 already accepts (CAP) would let them load it into their own dashboard.

### 4. "Who presses send?"

A provincial disaster committee official, always. Our agent drafts and stops. Our own Telegram channel needs an officer's approval for every post, and we never send calls or SMS.

### 5. "Who validated the agronomy?"

Nobody outside the team yet, and we say that plainly. The rules are simple and conservative: harvest ripe rice before water arrives, hold fertilizer before heavy rain, move seed and animals to high ground. We are asking CARDI and a provincial agriculture department to review them before the pilot. **[update with who was contacted and any reply.]**

### 6. "Is the Khmer voice actually good? Has a native speaker checked it?"

The `v6` voice script is pure Khmer with Khmer numerals and zero prepended English prompt text (verified live via Vertex STT: `0` Latin words on Cloud Run + GCS clips). Our Cambodian team members review the live `v6` clips by ear before Demo Day, and our planned pilot with commune chiefs includes a comprehension check where they repeat the field action back.

### 7. "Why did your slide say self-hosted / Not Cloud Run? Where does it actually run?"

During the build we ran the API on a self-hosted server to keep hosting cost at $0, which is why the submitted architecture slide showed that setup. Before Demo Day we completed the migration onto **Google Cloud Run (`asia-southeast1`, Singapore)** using our pre-built **Cloud Firestore Native**, **Cloud Storage** (Khmer MP3 cache), **Secret Manager**, **Cloud Tasks**, and OIDC-authenticated **Cloud Scheduler**—with **native Workload Identity (zero service-account keys)** calling **Vertex AI** and **Google Earth Engine**, paired with **Firebase Hosting**. The live prototype you are looking at right now (`ai-builder-cup-9f8cd.web.app`) hits Cloud Run in Singapore at ~220–343 ms median latency (`GET /api/v1/health` returns `"environment": "production", "repository": "firestore"`).

### 8. "An LLM in a life-safety system? What if it hallucinates?"

The model never decides the risk level; fixed rules do, and every warning opens to its evidence. Gemini writes, speaks, listens, checks radar imagery, and drafts—and an officer approves anything public. A deployed runtime grounding guard blocks ungrounded risk tiers or water levels, and on our 28-question bilingual Vertex AI eval (`13` Khmer, `15` English) it achieved **100% tool grounding**, **100% publish-guard compliance**, **23/23 (100%) numeric fidelity**, **84.6% Khmer purity**, and **78.6% (22/28)** strict all-checks pass.

### 9. "What does it cost?"

During the build we spent $0 incremental on a self-hosted server; for Demo Day we run always-on **Cloud Run (`asia-southeast1`, `min-instances=1`, `2 vCPU`) + Firestore + GCS** on GCP credits (list price for always-on demo sizing is tens of dollars to ~$100/month, not a paid bill). For a 30-commune pilot using scale-to-zero Cloud Run (`min-instances=0`), we budget **US$75/month** ($25 hosting + $50 Gemini, assumption)—about **$0.04 per household reached per season**. Field staff and training cost more than the software, and we say so.

### 10. "Can it scale to Laos, Vietnam or Thailand?"

The data side is regional: MRC runs about 138 hydro-met stations across the lower Mekong. To add a country we would swap in its commune map, its gauges and alarm levels, its language and its messaging app. The bot layer is one module, so Telegram could become Zalo in Vietnam or LINE in Thailand. We have not tested Gemini's voice quality in Lao, Vietnamese or Thai yet.

### 11. "What about data licensing?"

River telemetry is fetched live from MRC's public feeds (we do not redistribute raw MRC series), weather/GloFAS from Open-Meteo (CC BY 4.0 for non-commercial use; a paid commercial/gov tier is budgeted for a production PCDM pilot), commune boundaries from Cambodia's Ministry of Economy and Finance open portal, and Sentinel-1/2 imagery from Copernicus via Google Earth Engine. Formal data-sharing sign-off with MRC/MOWRAM is part of our proposed PCDM pilot.

### 12. "What personal data do you hold?"

Very little. For a Telegram subscriber, the chat ID, their commune and their crop stage. The audio of a voice question is transcribed and not stored. Coverage reports would show counts per commune, never names. We do not sell or share data with lenders or traders.

### 13. "How do you make money? Is this sustainable?"

Three routes, none earning yet. Yearly licences for district disaster committees. A trigger feed for anticipatory-action programmes, like the ones WFP runs, that pay out cash before a flood. Trigger data for parametric crop insurance. We dropped an earlier idea of selling risk scores to microfinance lenders, because that could raise loan costs for the farmers most at risk.

### 14. "Farmers don't use Telegram. Why build on it?"

Agreed, and that's why we don't ask farmers to. Only 17 of 400 surveyed farmers could install and use an agriculture app. Telegram reaches the relay layer: commune chiefs, extension officers, co-op leaders. They play our voice note on a loudspeaker or a shared phone. Facebook Messenger is next because that is where rural Cambodia is.

### 15. "What happens if your server goes down in the middle of a flood?"

The live API now runs managed on **Google Cloud Run (`asia-southeast1`, `min-instances=1`, auto-scaling up to 3)** backed by **Cloud Firestore Native**, **Cloud Storage**, and **Cloud Scheduler (OIDC)**—no longer a single laptop point of failure. Two extra layers protect the last mile: the PWA service worker caches the latest risk map and Khmer voice notes for offline rural 3G use, and once an officer exports a CAP 1.2 bulletin to EWS1294, delivery no longer depends on us.

### 16. "Why should a provincial committee trust a hackathon project?"

Because it doesn't ask for trust. Every warning shows the gauge reading, its age, the sensor checks and a limitations notice, the code is public, and nothing goes out without their own officer's approval.

### 17. "Why does the live map show 1,423 communes instead of 1,661?"

All 1,661 MEF communes are in the gazetteer; **238** of them map to the **Kampong Luong (`020106`)** gauge (`1,661 - 238 = 1,423`), which is currently timing out on MRC's upstream feed. Rather than fabricate readings for an offline gauge on a fresh database, MekongPulse scores the 10 live stations transparently and automatically scores the remaining 238 communes as soon as `020106` reports.
