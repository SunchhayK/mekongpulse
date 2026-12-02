# Demo run of show, fallbacks and morning checklist

Finale: Singapore, 4 Dec 2026 (Singapore is UTC+8, one hour ahead of Phnom Penh). Production runs 100% on **Google Cloud (`asia-southeast1` Singapore)**: Cloud Run (`https://mekongpulse-backend-bjaa3dcqpa-as.a.run.app`, 1 GiB / 2 vCPU, `min-instances=1`, Workload Identity), Cloud Firestore Native, Cloud Storage, Cloud Scheduler (OIDC), Vertex AI, Earth Engine, Telegram webhook (`@mekongpulse_bot`), and Firebase Hosting (`https://ai-builder-cup-9f8cd.web.app`). The self-hosted `labyrinth.ts` server stays warm as fallback #2.

## Roles

- **A (presenter):** laptop, slides, dashboard, the story.
- **B (operator):** phone, officer inbox, watches the clock and calls fallbacks.
- **Remote person in Phnom Penh (if available):** sits with the server, keeps it awake, can restart Docker and the tunnel. Shares a chat thread with B.

## The 5-second rule

If anything on screen has not responded 5 seconds after you click, B says "switching" and goes to the fallback for that segment. No apologising, no second click, no waiting for a spinner. A keeps talking over the switch.

## Fallback ladder (in order)

1. **Live GCP production (primary):** Firebase dashboard (`https://ai-builder-cup-9f8cd.web.app`) + Singapore Cloud Run (`https://mekongpulse-backend-bjaa3dcqpa-as.a.run.app`).
2. **Warm self-hosted standby (`labyrinth.ts`):** `https://mekongpulse-api.labyrinth.buzz` (PostgreSQL + FastAPI already up; redeploy Firebase Hosting + `deleteWebhook` + `docker compose start bot` if ever needed).
3. **Local stack on the demo laptop:** `./projects/scripts/run_dev.sh` (API on :8080, dashboard on :3000).
4. **Pre-recorded video (`submission/demo.mp4`, 3:44)** saved locally on the laptop and phone (never streamed), plus deck appendix screenshots.

Network: venue Wi-Fi first; B's phone hotspot as backup (tested at the venue, with the laptop already joined once so it reconnects in one click). A second phone on a different carrier if possible.

## Video cue points

Record one 2:00 screen capture of the full demo on 3 Dec, from the hosted stack, with the hero commune of that day. Name the file `demo-YYYYMMDD.mp4` and write down these timestamps:

| Cue | Content | Use when |
| --- | --- | --- |
| V1 | Dashboard loads with live counts | dashboard empty or API down |
| V2 | Commune page, Khmer voice note playing | audio stuck on "Preparing" |
| V3 | Phone: GPS pin, bot reply, voice note | Telegram slow or no signal |
| V4 | Phone: Khmer voice question and spoken answer | voice Q&A fails |
| V5 | Evidence panel and Sentinel-1 view, Gemini second opinion | Earth Engine or Gemini slow |
| V6 | Watch inbox: draft, tool list, Approve, phone buzz | approval or publish fails |

Open the video in a player paused at V1 before you go on stage, in its own window, one keystroke away.

## Segment by segment

| Time | Live action | Fallback |
| --- | --- | --- |
| 0:00 Hook | Play the Khmer MP3 from the laptop (downloaded the morning of; local file, not streamed) with the subtitle card | Same file is also in the video at V2 |
| 0:40 Phone | B shares a GPS pin in the hero commune; voice note plays | V3. If the voice question fails, V4 or skip it |
| 1:05 Dashboard | Hero commune page, evidence, Sentinel-1 panel | V5. If only the satellite tile is slow, talk over the evidence panel and skip the image |
| 1:40 Officer | B clicks Approve on the pre-run watch draft; phone buzzes | V6. If Approve succeeds but the phone does not buzz in 5 s, show the post in the Telegram desktop app instead |
| 2:15 onward | Slides only | none needed |

## Approval moment: read before you click

Approving posts to the public Telegram channel configured on the server. Before the finale:

- Decided (1 Dec): **Approve posts to the real public channel.** The post must be true on the day: approve only the HERO commune's draft at its live tier (Advisory is fine in a calm dry season; never stage a Warning).
- The phone that buzzes must follow that channel, with notifications on and sound up, Do Not Disturb off, and other chats muted.
- Run one approve-and-buzz on the morning of 4 Dec to confirm the path. Delete nothing afterwards without asking the team.

## Morning-of checklist (4 Dec, in order)

Start 3 hours before the slot.

**Cloud Run & live health (5 minutes)**

1. `curl -s https://mekongpulse-backend-bjaa3dcqpa-as.a.run.app/api/v1/health` returns `"status":"HEALTHY"`, `"environment":"production"`, `"repository":"firestore"`, `"mrc_station_connection":"CONNECTED"`.
2. `curl -s https://mekongpulse-backend-bjaa3dcqpa-as.a.run.app/api/v1/telemetry/latest` shows fresh readings (minutes old). Note which gauges are offline (e.g. `020106` Kampong Luong) and any rapid-rise Warnings (e.g. Koh Khel).
3. Open `https://ai-builder-cup-9f8cd.web.app/en/` once right before each judge visits to warm the 30 s Firestore `risk_map` cache (`~310 ms` warm vs. `2.8 s` cold miss).
4. Confirm `@mekongpulse_bot` responds to a GPS pin with a `v6` pure-Khmer voice note and zero spoken English prefix.

**Pick the hero commune**

6. Open the dashboard, Refresh, sort the risk list by tier.
7. Pick a Warning or Danger commune whose drivers include a river rule (level at or above alarm, rapid rise) or a rain rule. Reject any commune whose only driver is "water surface ... above commune ground" while its gauge is far below alarm. If no commune qualifies, the honest story is "the river is quiet today": demo with an Advisory commune and use V2/V3 for the Danger voice note.
8. Write the commune code and name on a card. Update the subtitle card and the hook MP3 for this commune.

**Prewarm (never generate audio on stage; a new voice note takes about 36 s)**

9. Open the hero commune page and press Listen until a duration shows. Do the same in `/km/` and for the crop stage you will mention.
10. Download that MP3 to the laptop for the hook.
11. In the bot, share a pin inside the hero commune and let the voice note load once.
12. If voice Q&A is in the build, ask the demo question once so the reply path is warm.
13. In the officer inbox, run the watch agent on the hero commune (about 18 s) and leave the draft pending for the live Approve.
14. Open the Sentinel-1 panel once so the tile and Gemini second opinion are cached.

**Laptop and phone**

15. Laptop on mains power, sleep off, screen saver off, notifications off, Focus mode on, browser zoom 100%, bookmarks bar hidden, personal tabs closed.
16. Tabs in order: slides, dashboard, hero commune page, officer inbox, video player paused at V1.
17. Phone: charged above 80%, Do Not Disturb off for Telegram only, other apps muted, screen mirroring tested with the venue cable or dongle, auto-lock off.
18. Hotspot tested; laptop remembers it.
19. Local stack started once on the laptop and closed again, so a cold start is fast if needed.
20. Final read of the numbers slide against `docs/evidence/facts.md`. Read today's live counts off the dashboard if you mention them; never use yesterday's.

## After the demo

Turn screen mirroring off before anyone opens a personal chat. Leave the server running; judges may open the live URL afterwards.
