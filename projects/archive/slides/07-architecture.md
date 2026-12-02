# Architecture diagram of the proposed solution

![Architecture](assets/diagrams/07-architecture.png)

**What runs today.** The dashboard is a static Next.js site on Firebase Hosting. The API, PostgreSQL and the Telegram bot run in Docker on our own server, reached through a Cloudflare tunnel. A host cron job runs the 15-minute sync. Audio sits on local disk.

**Why not Cloud Run yet.** The pilot does not need it, and the self-hosted box costs nothing extra. The Cloud Run deploy script exists and the code already supports Firestore and Cloud Storage, but we have not deployed it.

**Gemini layer.** Text and voice through Vertex AI, with an ordered fallback across four Gemini models. The assistant and watch agent call tools for river data, evidence, crop instructions, drafts and publishing. Every call is logged. Publishing waits for an officer.

Source: `diagrams/07-architecture.mmd` (updated; re-render the PNG before export).

Visual: architecture on the left, "runs today" notes on the right.
