# Estimated implementation cost

| Item | Today (live GCP) | 30-commune pilot |
| --- | --- | --- |
| API, database, audio, bot webhook | Cloud Run (`asia-southeast1`), Firestore, and Cloud Storage on GCP credits (scale-to-zero `min-instances=0` post-finale) | US$25/month budget (assumption) |
| Dashboard on Firebase Hosting | US$0 (Spark free tier) | US$0 |
| Gemini text, voice, and speech-to-text | Vertex AI on GCP credits (per-turn billing not yet exported) | US$50/month budget (assumption, replace with billing data) |
| MRC, Open-Meteo, Telegram | US$0 (open data and free API) | US$0 |
| Sensors and hardware | US$0 | US$0 |

**Per household.** About US$0.04 of technology cost per household reached per flood season (US$75 × 5 months ÷ about 10,000 households; every input is on the impact slide).

Repeat plays cost nothing. Voice notes are cached on Cloud Storage, so the second listener uses no Gemini call.

Not included: field staff, training, and printing. These cost more than the software and belong in a partner budget.

Visual: three-column table, one highlight band for the per-household cost. Label "assumption" on the slide.
Source: `docs/evidence/facts.md`.
