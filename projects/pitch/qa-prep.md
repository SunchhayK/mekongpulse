# Q&A prep

Rules for answering: lead with the direct answer in one sentence, give one fact, stop. If we have not measured something, say so first. Every number here is in `../../docs/evidence/facts.md`. Lines marked **[confirm]** need a team member to check before 4 Dec.

### 1. "Your map shows Danger in the dry season. Is it broken?"

Yes, that was a real false alarm, and we found it ourselves. One rule compared the river's water surface with a coarse 90-metre elevation point for each commune, so low-lying communes showed Danger even with every gauge 4 to 11 m below alarm. On 1 December, 8 communes were in Danger for that reason. The fix only lets that rule fire when the river is within 1.5 m of its alarm level. Replaying November's real gauge data, it removes all 25 communes that the rule alone had put at Warning or above. **[confirm the fix is merged and deployed before saying "fixed".]**

### 2. "What is your hit rate? Did you backtest it?"

Yes, against Sentinel-1 SAR flood ground truth for the 2026 wet season (`1,157` replayed communes, `369` SAR-flooded, `14`-day lead window, merged `1.5 m` elevation gate). At **DANGER+**, **94 of 100** escalated communes actually flooded on Sentinel-1 (**6.0% false-alarm ratio**, **0.8% false-alarm rate**, **10.0-day median lead**), with **45 of 369 (12.2%)** warned inside the 14-day pre-flood window (the remaining 49 were flagged after SAR already showed water). We will not claim rain closes that recall gap: replaying Open-Meteo Historical Archive rain and soil moisture with zero rule changes only nudges `WARNING+` recall from `12.2%` to `13.3%` (raising `WARNING+` FAR from `36.5%` to `53.0%`) and leaves `DANGER+` unchanged at `12.2%` / `6.0%` FAR. Most missed floods sit on western tributaries outside the 7 MRC mainstream gauges or start as early paddy ponding before the mainstream rises; we still want NCDM's affected-commune list as a human-impact cross-check.

### 3. "Why not just use EWS1294?"

We do. EWS1294 owns the call, the loudspeaker and the radio, and it reaches about 190,000 registered users. It does not carry crop advice, and officials write each message from river levels by hand. We give the provincial officer a ready Khmer bulletin and voice note for a named commune. A proposed export in the alert format EWS1294 already accepts (CAP) would let them load it into their own dashboard.

### 4. "Who presses send?"

A provincial disaster committee official, always. Our agent drafts and stops. Our own Telegram channel needs an officer's approval for every post, and we never send calls or SMS.

### 5. "Who validated the agronomy?"

Nobody outside the team yet, and we say that plainly. The rules are simple and conservative: harvest ripe rice before water arrives, hold fertilizer before heavy rain, move seed and animals to high ground. We are asking CARDI and a provincial agriculture department to review them before the pilot. **[update with who was contacted and any reply.]**

### 6. "Is the Khmer voice actually good? Has a native speaker checked it?"

**[confirm: which Khmer-speaking team members listened, how many clips, what they changed.]** The voice script is written in pure Khmer with Khmer numerals, and our eval set checks that Khmer answers contain no Latin script. The user calls we are setting up with commune chiefs include a comprehension check: we play a voice note and ask them to repeat the instruction back.

### 7. "Why is it self-hosted and not on Cloud Run?"

Honest answer: the API runs on our own server behind a Cloudflare tunnel because that cost us nothing during the build **[confirm: GCP project had no billing account during the build; README section 4]**. The code already supports Firestore and Cloud Storage and the deploy script exists, but we chose not to migrate three days before a live demo. For a pilot with a government partner it should run in a managed cloud with monitoring. The dashboard is on Firebase Hosting and all the AI runs on Gemini through Vertex AI.

### 8. "An LLM in a life-safety system? What if it hallucinates?"

The model never decides the risk level; fixed rules do, and every warning opens to its evidence. Gemini writes, speaks, listens and drafts. An officer approves anything public. We test the assistant on 28 Khmer and English questions that check it calls a tool before stating any level and that every number it says came from a tool. **[confirm the Gemini eval run is done; quote its numbers with "on 28 questions".]** **[confirm the runtime grounding guard merged before mentioning it.]**

### 9. "What does it cost?"

Today, nothing extra for hosting: our own server, a free tunnel and Firebase's free tier. For a 30-commune pilot we budget US$75 a month, which is our assumption, not a bill. That works out to about four cents per household reached per season. Field staff and training cost more than the software, and we say so.

### 10. "Can it scale to Laos, Vietnam or Thailand?"

The data side is regional: MRC runs about 138 hydro-met stations across the lower Mekong. To add a country we would swap in its commune map, its gauges and alarm levels, its language and its messaging app. The bot layer is one module, so Telegram could become Zalo in Vietnam or LINE in Thailand. We have not tested Gemini's voice quality in Lao, Vietnamese or Thai yet.

### 11. "What about data licensing?"

The river data comes from MRC's public feeds, weather from Open-Meteo, commune boundaries from the Ministry of Economy and Finance's open portal, and satellite data from Copernicus via Earth Engine. We fetch MRC data live and do not republish the raw series. **[confirm: MRC's redistribution terms and Open-Meteo's licence and attribution requirements.]**

### 12. "What personal data do you hold?"

Very little. For a Telegram subscriber, the chat ID, their commune and their crop stage. The audio of a voice question is transcribed and not stored. Coverage reports would show counts per commune, never names. We do not sell or share data with lenders or traders.

### 13. "How do you make money? Is this sustainable?"

Three routes, none earning yet. Yearly licences for district disaster committees. A trigger feed for anticipatory-action programmes, like the ones WFP runs, that pay out cash before a flood. Trigger data for parametric crop insurance. We dropped an earlier idea of selling risk scores to microfinance lenders, because that could raise loan costs for the farmers most at risk.

### 14. "Farmers don't use Telegram. Why build on it?"

Agreed, and that's why we don't ask farmers to. Only 17 of 400 surveyed farmers could install and use an agriculture app. Telegram reaches the relay layer: commune chiefs, extension officers, co-op leaders. They play our voice note on a loudspeaker or a shared phone. Facebook Messenger is next because that is where rural Cambodia is.

### 15. "What happens if your server goes down in the middle of a flood?"

Today that is a single point of failure, and the pilot plan fixes it with managed hosting and uptime alerts. Two things soften it: the dashboard caches the last data and voice notes for offline use, and if the bulletin went through EWS1294 it no longer depends on us.

### 16. "Why should a provincial committee trust a hackathon project?"

Because it doesn't ask for trust. Every warning shows the gauge reading, its age, the sensor checks and a limitations notice, the code is public, and nothing goes out without their own officer's approval.
