# MekongPulse demo script (long walkthrough)

**Length:** 3:40. **Hard stop:** 4:00. Use this for booth demos and the recorded video. For the 3:00 finale pitch use `pitch/pitch-script.md` and `pitch/run-of-show.md`.

Numbers rule: never read a number off a slide that the live dashboard can contradict. Read counts from the dashboard on the day. Fixed facts come from `../docs/evidence/facts.md`.

## Before you start, not timed

1. Pick the hero commune (call it **HERO**, write its code on a card). Open `https://ai-builder-cup-9f8cd.web.app/en/`, press **Refresh**, open the risk list, and choose a Warning or Danger commune whose driver is a river rule ("level ... >= alarm stage", "rapid rise", or a rain rule). Avoid communes whose only driver is "water surface ... above commune ground" while every gauge is far below alarm: that is the dry-season elevation false alarm a judge can catch. If nothing is above Normal, use the pre-recorded video for the voice segment and say so.
2. Open `https://ai-builder-cup-9f8cd.web.app/en/commune/?code=HERO`. Press **Listen** and wait for a duration. Pause at 0:00. This caches the Khmer MP3.
3. Open `https://ai-builder-cup-9f8cd.web.app/en/assistant/`. Sign in with the officer passcode. Focus HERO and run **Draft a status update**. Expand **Tools used**. Leave it on screen.
3a. Warm the Gemini radar second opinion for HERO (one Earth Engine + Gemini call, then cached per radar pass):
   `curl -fsS https://mekongpulse-api.labyrinth.buzz/api/v1/communes/HERO/satellite/opinion | python3 -m json.tool`
   Check that `agreement` is not `inconclusive`. If it is, read `caveats` (no radar pass, Earth Engine or Gemini not configured) and skip the second-opinion card in the demo. Re-run after any backend restart: the cache is in memory unless `REDIS_URL` is set.
4. On the phone, open **@MekongPulseBot**, share a GPS pin inside HERO, pick the stage, and let the voice note load. Leave the chat open.
5. Browser zoom 100%. Hide bookmarks. Mute notifications. Close personal tabs.
6. Tabs in order: dashboard, HERO commune page, assistant, slide deck.

The officer session lasts 12 hours. A new voice note takes about 36 s to generate (measured), so never generate audio live.

## Run of show

### 0:00-0:20 | Hook

**Show:** Dashboard.

**Say:** "Cambodia's rivers are measured every 15 minutes. MRC and Google Flood Hub publish the level in meters. A farmer still doesn't know what to do in her field. MekongPulse turns the reading into a spoken Khmer instruction."

### 0:20-0:50 | The basin picture

**Show:** Risk bar and station table. Read today's counts from the screen.

**Say:** "Eleven MRC gauges, all 1,661 communes, scored every 15 minutes. Today the board shows [read counts]. Fixed rules make the call. Gemini never guesses the risk level."

**Do:** Click HERO in the risk list.

### 0:50-1:35 | The last mile

**Show:** HERO commune page.

**Do:** Press **Listen**, play 8 to 10 seconds, pause.

**Say:** "The commune chief gets this Khmer voice note, the evidence and the field instruction. Ripening rice means harvest now. Young rice in heavy rain means hold the fertilizer. The link plays the same audio on a phone or a loudspeaker."

### 1:35-2:05 | Why the warning can be trusted

**Show:** Scroll to **How we know this**, then the Sentinel-1 view.

**Say:** "Every warning opens to its evidence: the gauge reading and its age, sensor checks, cross-checks with rain and global forecasts, and a confidence score. The radar view shows standing water from Sentinel-1, and Gemini reads it as a second opinion."

**Optional, if step 3a returned an opinion:** Scroll to **Satellite & flood extent** and point at the **Gemini second opinion** card.

**Say:**
"Gemini looks at the dry-season radar and the latest Sentinel-1 pass and tells us whether the water on the ground agrees with the forecast, in Khmer and English. It is a second opinion. It never changes the official level. If it sees more water than predicted, it lands in the officer's watch inbox for review."

### 2:05-2:50 | Officer assistant

**Show:** Pre-warmed draft with **Tools used** expanded. Click **Approve**: it posts to the public Telegram channel, and the phone on the stand buzzes.

**Say:** "The assistant pulled the station evidence and commune risk, then wrote the bilingual draft. Every tool call is listed. Nothing goes public until an officer approves it."

### 2:50-3:20 | Telegram

**Show:** Phone with @MekongPulseBot.

**Say:** "A farmer or chief shares a GPS pin. The bot finds the commune and plays the Khmer voice note. They can ask a question by voice and get a spoken Khmer answer. /report sends what actually happened back to the dashboard."

### 3:20-3:40 | Close

**Say:** "Under the hood: Gemini on Vertex AI for text, voice and listening, Firebase Hosting, and an API we host ourselves. 500+ automated tests. Next: a 30-commune pilot that feeds officer-approved Khmer bulletins into EWS1294. Forecasters publish meters. We tell a farmer what to do next."

## If something fails

Fallbacks, cue points and the 5-second rule are in `pitch/run-of-show.md`.

- **Dashboard empty:** Refresh once, wait 5 seconds, then switch to the recorded video at cue V1.
- **Audio still preparing:** play the recorded clip (cue V2) or read the Khmer text. Do not wait.
- **Assistant slow:** use the pre-warmed answer. Never start a live assistant turn in the timed slot.
- **Telegram fails:** skip it and replay 5 seconds of the commune voice note.

## Do not

- **Approve** posts to the real public channel (team decision, 1 Dec). Approve only a draft that is true on the day, for the HERO commune at its live tier. Never approve a staged or test message.
- Do not switch crop stages live unless that stage was pre-warmed.
- Do not quote a hit rate, a lead time or hectares protected. None are measured yet.
- Do not say the API runs on Cloud Run. It is self-hosted.

## URLs

- Dashboard: `https://ai-builder-cup-9f8cd.web.app/en/`
- Commune page: `https://ai-builder-cup-9f8cd.web.app/en/commune/?code=HERO` (Khmer: `/km/commune/?code=HERO`)
- Officer assistant: `https://ai-builder-cup-9f8cd.web.app/en/assistant/`
- Bot: `@MekongPulseBot`
- Repo: `https://github.com/SunchhayK/mekongpulse`
