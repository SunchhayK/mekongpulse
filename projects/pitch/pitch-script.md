# Finale pitch script (3:00)

Two speakers. **A** runs the story and the laptop. **B** holds the phone and runs the officer screen. Start the timer on the first sound, not the first word.

Numbers rule: every number spoken here is in `../../docs/evidence/facts.md`. Live counts (how many communes are in Danger today) are read off the screen, never memorised.

All four features marked ⚑ (the dry-season false-alarm fix, the Gemini Sentinel-1 second opinion, Telegram voice questions with Khmer voice replies, and the runtime grounding guard) are merged on `integrate/finale-judge-fixes`. The radar second opinion and voice questions have only been tested offline: run each one live on the deployed build the morning of the demo. If one fails there, cut its ⚑ line and use the fallback line next to it.

## 0:00-0:20 | Hook (20 s)

**Screen:** full-screen card with a paddy-field illustration and the hero commune name and province (picked the morning of the pitch, see `run-of-show.md`). Below it, English subtitles.

**Sound:** the real Khmer voice note for the hero commune, 8 seconds, at full volume. Subtitles are the English bulletin text from the same commune page, cut to two lines. Make the subtitle file the morning of the pitch from the live page; do not translate from memory.

**A says (over the last seconds of audio, then alone):**
"That is a flood warning in Khmer. It tells a rice farmer to harvest now, before the water reaches her field.
Meet Bopha. She is not a real person, she is who we build for: 1.5 hectares of jasmine rice by the Mekong, a land-backed loan, and a phone she uses for calls and voice notes, not apps."

## 0:20-0:40 | The gap (20 s)

**Screen:** one slide, three short lines.

**A says:**
"In 2022, floods hit 152,386 hectares of Cambodian farmland.
The river data exists. MRC and Google Flood Hub publish water levels in meters. The national warning line, EWS1294, calls people about the hazard.
Nobody tells Bopha what to do in her field, in Khmer, in time."

## 0:40-2:15 | Live demo (95 s)

### 0:40-1:05 | Phone: GPS pin to Khmer voice (25 s)

**B** shares a GPS pin inside the hero commune with @MekongPulseBot, phone mirrored on the big screen.

**A says:**
"Bopha's commune chief drops a pin. The bot finds the commune, the risk level and her crop stage, and answers with a Khmer voice note."

**B** plays 5 seconds of the voice note. ⚑ If voice questions merged: B holds the mic and asks a short Khmer question ("ទឹកនឹងមកដល់ពេលណា?", "When will the water arrive?"); the bot answers in Khmer voice. Fallback: skip the question and let the note play 5 more seconds.

### 1:05-1:40 | Dashboard: evidence and the satellite second opinion (35 s)

**A** switches to the hero commune page on the dashboard.

**A says:**
"Behind that voice note is evidence an official can check. The gauge reading and how old it is. Sensor checks. Cross-checks with rain and two global forecasts. A confidence score.
⚑ Here is the Sentinel-1 radar pass over the commune. Gemini looks at the image and gives a second opinion: does it see standing water that agrees with the river reading?"
Fallback for ⚑: "Here is the Sentinel-1 radar layer for the same commune, so an officer can see standing water for themselves."

### 1:40-2:15 | Officer: agent drafts, officer approves, phone buzzes (35 s)

**B** has the watch inbox open with a pre-run draft for the hero commune.

**A says:**
"When a commune moves up a level, an agent wakes up. It pulls the evidence, writes a bilingual draft, and stops. Here is every tool it called. It cannot post on its own."

**B** clicks **Approve**. The phone on the stand buzzes with the channel post.

**A says:**
"An officer approves. The post goes out in Khmer, with the voice note, to everyone who follows the channel."

## 2:15-2:35 | Why trust it (20 s)

**Screen:** the "What Gemini does" slide (`../slides/14-gemini-roles.md`).

**A says:**
"Gemini explains, speaks, listens, and acts, but it never decides the risk level. Fixed, published rules do, and you saw the evidence for them.
Every number the assistant says has to come from a tool. ⚑ A grounding guard blocks answers that break that rule, and we test it with 28 Khmer and English questions."
Fallback for ⚑: "We test that with 28 Khmer and English questions."

## 2:35-3:00 | Impact and the ask (25 s)

**Screen:** impact slide (`../slides/13-impact.md`).

**A says:**
"A 30-commune pilot reaches about 10,000 farming households through the people they already listen to: commune chiefs, extension officers, co-op leaders with a loudspeaker. About four cents of technology per household per season. The numbers behind that are on the slide, assumptions marked.
We are not replacing EWS1294. We want to feed it: an officer-approved Khmer bulletin that a provincial disaster committee can send through the system it already runs.
Our ask: one provincial committee and 30 communes for next flood season."

**B** (last line): "Forecasters publish meters. We tell Bopha what to do next."

## Timing check

| Segment | Start | Length |
| --- | --- | --- |
| Hook | 0:00 | 20 s |
| Gap | 0:20 | 20 s |
| Demo: phone | 0:40 | 25 s |
| Demo: dashboard | 1:05 | 35 s |
| Demo: officer | 1:40 | 35 s |
| Why trust | 2:15 | 20 s |
| Impact and ask | 2:35 | 25 s |

If you are behind at 1:40, cut the Sentinel-1 sentence next time and drop "Here is every tool it called" now.

## Words to avoid on stage

ReAct, ADK, STRtree, invariant, FR-anything, version numbers, "0% hallucination", "guarantees", "protects 2,500 hectares", "36 to 72 hours" (unless you add "is our target").

**Slide 8 live bridge (1 sentence):** "Slide 8 was frozen at submission while we built self-hosted; before Demo Day we migrated the entire backend onto Cloud Run, Firestore, Cloud Storage, and OIDC Cloud Scheduler in Singapore with Workload Identity—and `/api/v1/health` is live right now."
