# Prototype performance report / benchmarking

| Path | Measured | Note |
| --- | --- | --- |
| Dashboard on Firebase Hosting | first byte 191 ms; main content 491 ms | static site, global CDN |
| Risk map over the public API | 443 ms; 25 to 66 ms on the server itself | 52.5 KiB compressed |
| Officer assistant, one tool call | 11.5 s | Vertex AI |
| Watch agent, three tool calls and a draft | 17.8 s | Vertex AI |
| Khmer speech to text, 60 s clip | 6.3 s | Vertex AI |
| New Khmer voice note | 35.9 s first time; 25 ms after | cached by content |
| 15-minute sync | 1.65 to 1.87 s | cached weather |

**Code.** 500+ automated tests across the engine, API, bot and dashboard. GPS to commune in under a millisecond.

**Honest gap.** We replayed four real river seasons through the engine, but we have not yet scored it against a list of flooded communes. The harness is ready and the data request is the next step.

Measured 18 Oct 2026 (latency) and 1 Dec 2026 (tests, lookup). Method: `projects/BENCHMARKS.md`, `docs/evidence/facts.md`.

Visual: 7-row table, then one line for code and one for the honest gap.
