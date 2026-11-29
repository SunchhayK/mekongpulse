# MekongPulse

## Frontend theme and UI invariants

- Preserve the Byte Lab ("river lab") palette (`--navy: #213a63`, `--navy-deep: #17293f`, `--sky: #0ea5e9`, `--sky-deep: #0369a1`, `--mist: #eef2f7`, `--ink: #0f172a`, `--slate: #526079`), `IBM_Plex_Sans` + `Kantumruy_Pro` + `IBM_Plex_Mono` fonts, and the `#213a63` wave `BrandMark` matching `projects/frontend/src/app/icon.svg` and `public/icon.svg` unless rebranding is explicitly requested.
- Keep `letter-spacing: 0 !important` on Khmer text (`html[lang="km"]`, `[lang="km"]`) with generous line-heights (`1.45` headings, `1.75` body) so Khmer syllable clusters never split.
- Keep `isolation: isolate; z-index: 1` on `.basin-map-frame` (higher `z-index` on `.top-app-bar` and `.bottom-nav`) so Google Maps overlays and controls never render over sticky navigation on scroll.
- Keep `projects/frontend/src/messages/en.json` and `km.json` in 1:1 key parity.

## Verification and deploy

- `projects/frontend` builds both `standalone` and static `export` (`trailingSlash: true`). Verify frontend changes with:
  `cd projects/frontend && bun test && npm run typecheck && npm run build && NEXT_OUTPUT=export npm run build`
- `.env.production` omits `PUBLIC_BASE_URL`, so running `./scripts/deploy_web_firebase.sh` with no arguments fails. Deploy the Firebase Hosting dashboard (`ai-builder-cup-9f8cd`) against the hosted `labyrinth.ts` API using:
  `cd projects && DRY_RUN=0 ./scripts/deploy_web_firebase.sh https://mekongpulse-api.labyrinth.buzz`
- When only `projects/frontend/` changes, skip rebuilding the `labyrinth` backend/bot containers (see `README.md`).
- `https://mekongpulse-api.labyrinth.buzz` only allows Firebase Hosting origins in `CORS_ORIGINS`; browser requests from `http://localhost:3000` fail CORS preflight, so test live API flows against a local backend or the deployed Firebase site.
