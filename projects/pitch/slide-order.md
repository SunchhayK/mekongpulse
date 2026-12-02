# Slide order for the finale

The template forces 12 sections in a fixed order for the written submission. On stage you have 3 minutes, and the judges score Technical & GenAI (40%), Problem & impact (25%), Innovation (25%) and UX (10%). Show fewer slides, in the order the story needs. Keep the full set as an appendix for Q&A.

## On stage (6 slides plus the live demo)

| # | Slide | Source | Seconds | Why |
| --- | --- | --- | --- | --- |
| 1 | Hook card: hero commune name, subtitles for the Khmer voice note | new, built the morning of | 20 | Opens on the product's actual output, in Khmer |
| 2 | Problem and gap, three lines | `../slides/01-problem-statement.md`, cut to the 2022 figure, the meters-not-actions gap and EWS1294 | 20 | Problem alignment (25%) |
| 3 | Live demo (no slide; phone and dashboard) | `pitch-script.md` | 95 | Technical and UX in one go |
| 4 | What Gemini does, and what it does not do | `../slides/14-gemini-roles.md` (new) | 20 | GenAI is 40% of the score; this is where it is argued |
| 5 | Impact model | `../slides/13-impact.md` (new) | 15 | Replaces the 2,500 ha target with a sourced funnel |
| 6 | Ask: 30-commune pilot feeding EWS1294 | `../slides/12-future-development.md`, "Next 90 days" band only | 10 | Ends on a concrete next step |

## Appendix (in this order, for Q&A)

1. Evidence: the backtest replays and the gap (`../../docs/evidence/backtest.md`). For "what's your hit rate?"
2. Architecture (`docs/diagrams/architecture-v2.png` — now live on **Cloud Run + Firestore + GCS + Cloud Scheduler OIDC** in Singapore `asia-southeast1` with Workload Identity; note submitted Slide 8 was frozen pre-cutover and prove Cloud Run live via `/api/v1/health`).
3. Cost table (`../slides/09-estimated-cost.md`). For "what does it cost?"
4. National warning chain and the proposed EWS1294 export (`../../product-report.md` §1.7.1; make a one-slide version). For "who presses send?"
5. Benchmarks (`../slides/11-benchmarks.md`).
6. Opportunities and competitors (`../slides/03-opportunities.md`).
7. Features (`../slides/04-features.md`), process flow (`05`), wireframes (`06`), technologies (`08`), snapshots (`10`).

Move to the appendix: features, process flow, wireframes, technologies, snapshots, benchmarks, cost, architecture. The demo shows all of them faster than a slide can.

## New slide: "What Gemini does"

Full content is in `../slides/14-gemini-roles.md`. On the slide itself:

- Title: **What Gemini does. What it doesn't.**
- Five icons in a row, one word and one line each:
  - **Explains.** Turns the rule-based bulletin into plain spoken Khmer.
  - **Speaks.** Gemini TTS makes the Khmer voice note.
  - **Listens.** Khmer voice questions in, spoken Khmer answers out.
  - **Checks.** Reads the Sentinel-1 radar image as a second opinion.
  - **Acts.** Drafts the post; an officer approves it.
- One line across the bottom, in the accent colour: **The risk level comes from published rules, never from the model.**
- Small footer: "Every number Gemini says must come from a tool. Tested on 28 Khmer and English questions." Add the score only after the real Gemini eval run is committed.

Drop the "Checks" or "Listens" icon if that feature has not merged into the demo build.

## Written submission (.pptx)

Keep the template's 12-section order for the PDF, add slides 13 (impact) and 14 (Gemini's roles) after section 12, and apply the manual edits listed in `../../docs/evidence/facts.md` under "Manual edits for ByteLab_Submission_MekongPulse.pptx". Re-render the process-flow and architecture PNGs from `../slides/diagrams/*.mmd` first: the current images still say 4 gauges.
