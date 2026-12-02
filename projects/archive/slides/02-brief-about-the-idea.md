# Brief about the idea

**MekongPulse turns a river reading into a spoken Khmer instruction for the field, and gives commune chiefs the evidence behind it.**

## What it does

1. Reads 11 MRC river gauges plus Open-Meteo rain and soil data every 15 minutes.
2. Scores all 1,661 Cambodian communes as Normal, Advisory, Warning or Danger with fixed, written rules.
3. Combines the risk, the crop and its growth stage into a field instruction, such as "harvest the ripe rice now" or "hold the fertilizer".
4. Gemini speaks it in Khmer. Relay people play it from Telegram, the web page or a loudspeaker.

## Who it serves

- Commune chiefs and relay people get Khmer voice notes to play aloud or forward.
- Extension officers get the evidence, ready-made drafts, and a publish button that needs their sign-off.
- Farmers get the instruction, spoken, with nothing to read or install.

**Where Gemini works.** It writes and speaks the Khmer bulletin, listens to Khmer voice questions and answers by voice, reads Sentinel-1 radar images as a second opinion, and runs an assistant that drafts updates for an officer to approve. It never decides the risk level.

**Status.** Working prototype with 500+ automated tests. Dashboard on Firebase Hosting, API self-hosted.

Visual: four-step strip with icons (read, score, advise, speak). Gemini roles callout below it.
