# Architecture diagram of the proposed solution

![Architecture](../../docs/diagrams/architecture-v2.png)

**What runs in production.** The static Next.js 14 PWA runs on Firebase Hosting (`ai-builder-cup-9f8cd.web.app`). The FastAPI backend and Telegram webhook run on Google Cloud Run in Singapore (`asia-southeast1`) with Workload Identity (zero service-account key files), backed by Cloud Firestore Native, Cloud Storage for cached Khmer MP3s, Cloud Tasks, Secret Manager, and three OIDC Cloud Scheduler jobs.

**Warm rollback standby.** A self-hosted Docker Compose stack (FastAPI + PostgreSQL behind a Cloudflare tunnel) stays available as a low-cost fallback.

**Gemini layer.** Text, voice, speech-to-text, and radar checks run through Vertex AI, with an ordered fallback across four Gemini models. The assistant and watch agent call tools for river data, evidence, crop instructions, drafts, and publishing. Every call is logged, and publishing waits for an officer.

Source: `docs/diagrams/architecture-v2.puml`.

Visual: architecture on the left, live GCP production notes on the right.
