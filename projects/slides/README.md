# AI Builder Cup 2026 slide content

Team ByteLab. Track: Sustainability & Social Impact.

One file per template slide. Copy the title, bullets, and visual note into the deck. The set is 14 content slides; 13 and 14 are new (impact model, Gemini's roles). Slide 1 carries the team line, so no separate cover slide is included. Every number must match `../../docs/evidence/facts.md`. Recommended order for the finale: `../pitch/slide-order.md`.

| # | Slide | File | Visual |
|---|---|---|---|
| 1 | Problem statement | `01-problem-statement.md` | 3 stat cards + gap arrow |
| 2 | Brief about the idea | `02-brief-about-the-idea.md` | 4-step strip |
| 3 | Opportunities | `03-opportunities.md` | 3 columns |
| 4 | Features | `04-features.md` | 2x3 feature cards |
| 5 | Process flow | `05-process-flow.md` | Mermaid flow |
| 6 | Wireframes | `06-wireframes.md` | 3-screen block layout |
| 7 | Architecture | `07-architecture.md` | Mermaid architecture |
| 8 | Technologies | `08-technologies.md` | Stack table |
| 9 | Estimated cost | `09-estimated-cost.md` | Service cost table + coverage line |
| 10 | Prototype snapshots | `10-snapshots.md` | 3 screenshots |
| 11 | Benchmarks | `11-benchmarks.md` | Service-path benchmark table |
| 12 | Future development | `12-future-development.md` | 3-column roadmap |
| 13 | Impact model | `13-impact.md` | Funnel with assumption tags |
| 14 | Gemini's roles | `14-gemini-roles.md` | Five icons + "rules decide risk" line |

## Assets

- `assets/screenshots/` has three prototype screens: console, officer assistant, Khmer commune page.
- `assets/diagrams/` has rendered PNGs for slides 5 and 7. They predate the 11-gauge update in `diagrams/*.mmd`; re-render before export.
- `diagrams/` has the editable Mermaid sources. Paste a `.mmd` file into Mermaid Live or render with `mmdc`.

Slide 9 separates today's self-hosted cost from the pilot budget and labels every assumption. Slide 11 separates service-path latency from code metrics and states the backtest gap.

## Presenter script

See `../pitch/pitch-script.md` (3:00 pitch) and `../pitch/run-of-show.md` (demo cues, fallbacks, morning-of checklist). `../demo-script.md` is the longer walkthrough.

## Sources

- Product: `../../product-report.md`
- Technical: `../../technical-report.md`
- Research: `../../research/landscape.md`
- Benchmarks: `../BENCHMARKS.md`
- Facts table: `../../docs/evidence/facts.md` (test counts measured 1 Dec 2026: 488 on main, 516 on the evidence branch).
