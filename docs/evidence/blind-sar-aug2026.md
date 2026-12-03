# Blind Sentinel-1 SAR second opinion benchmark (August 23, 2026)

This report records the live production A/B benchmark of MekongPulse's blind two-stage Gemini Sentinel-1 SAR second opinion (`GET /api/v1/communes/{code}/satellite/opinion?scene_date=2026-08-23&replay_tier=...`).

## Method and setup

- **Run date:** 2026-12-03T14:02Z to 2026-12-03T14:29Z (UTC)
- **Model and decoding:** `gemini-3.8-flash`, `temperature=0.0`, strict JSON schema (`_BlindModelVerdict`)
- **Blind protocol:** Gemini is never shown the official risk tier, lead time, or Earth Engine flooded-area percentage. Agreement (`consistent`, `more_water_than_predicted`, `less_water_than_predicted`, `inconclusive`) is computed deterministically in `reconcile_blind_verdict()`.
- **Two rendering variants tested on the exact same 10 Kandal communes (`2026-08-23` onset pass):**
  - **v2 baseline (`mekongpulse-backend-00005-may`):** Two monochrome Sentinel-1 VV PNGs (`-25` to `0 dB`), unclipped bounding box with no commune polygon outline.
  - **v3 production (`mekongpulse-backend-00007-dod`, live):** Tightened `-22` to `-4 dB` stretch, 2 px yellow commune polygon outline on every image, plus a third standard UNOSAT/ESA **multi-temporal SAR RGB change composite** (`R = dry_vv`, `G = recent_vv`, `B = recent_vv`, zero thresholds or GEE flood masks) where newly dark floodwater renders red, permanent water stays black, unchanged land stays grey/white, and receding/growing crops render cyan.
- **Sample (n = 10 Kandal communes on 2026-08-23):**
  - 5 SAR-flooded communes crossing the Earth Engine 8% new-water threshold (`docs/evidence/backtest-runs/truth-sentinel1-2026.csv`, `sar-passes-2026.json`): `080404`, `081307`, `080407`, `080408`, `080201`.
  - 5 SAR-dry floodplain communes staying below 8% all season: `080101`, `080105`, `080109`, `080115`, plus `080104` Boeng Khyang (one of the 6 `DANGER` false alarms in the 2026 wet-season backtest; GEE measured 3.47% new water on Aug 23).

## Production results: v3 multi-temporal RGB composite (`00007-dod`, n = 10)

| Code | Commune | Aug 23 GEE SAR % | GEE truth (>=8%) | Aug 23 tier | v2 monochrome extent | v3 RGB extent | v3 RGB band | v3 quadrants | v3 agreement | v3 strict match |
|---|---|---|---|---|---|---|---|---|---|---|
| `080404` | Kaoh Thum Ka | 8.66% | Flooded | `DANGER` | `none` (`0-2%`) | `none` | `0-2%` | `["west", "northwest"]` | `less_water_than_predicted` | No (FN) |
| `081307` | Akrey Ksat | 14.16% | Flooded | `DANGER` | `none` (`0-2%`) | `none` | `0-2%` | `[]` | `less_water_than_predicted` | No (FN) |
| `080407` | Leuk Daek | 27.61% | Flooded | `DANGER` | `localized` (`2-10%`) | `localized` | `2-10%` | `["south"]` | `consistent` | **Yes (TP)** |
| `080408` | Pou Ban | 11.84% | Flooded | `DANGER` | `none` (`0-2%`) | `localized` | `2-10%` | `["northwest", "north", "center"]` | `consistent` | **Yes (TP, improved)** |
| `080201` | Banteay Daek | 11.68% | Flooded | `DANGER` | `none` (`0-2%`) | `none` | `0-2%` | `[]` | `less_water_than_predicted` | No (FN) |
| `080101` | Ampov Prey | 1.56% | Dry | `ADVISORY` | `localized` (`0-2%`) | `none` | `0-2%` | `[]` | `consistent` | **Yes (TN, improved)** |
| `080105` | Cheung Kaeub | 6.35% | Dry | `ADVISORY` | `none` (`0-2%`) | `none` | `0-2%` | `[]` | `consistent` | **Yes (TN)** |
| `080109` | Kouk Trab | 2.09% | Dry | `ADVISORY` | `none` (`0-2%`) | `none` | `0-2%` | `[]` | `consistent` | **Yes (TN)** |
| `080115` | Preaek Roka | 3.02% | Dry | `ADVISORY` | `none` (`0-2%`) | `none` | `0-2%` | `["west", "northeast"]` | `consistent` | **Yes (TN)** |
| `080104` | Boeng Khyang | 3.47% | Dry (<8%) | `DANGER` (FA) | `localized` (`0-2%`) | `localized` | `2-10%` | `["north", "southeast"]` | `consistent` | No (FP vs 8%)* |

*\*Note on `080104` Boeng Khyang: Earth Engine measured 3.47% new standing water on August 23 (below the 8% commune-wide flood threshold), which physically sits inside the `2-10%` (`localized`) band Gemini estimated.*

### A/B comparison (August 23 onset pass, n = 10)

| Metric | v2 monochrome (`00005-may`) | v3 multi-temporal RGB + boundary (`00007-dod`) | Delta |
|---|---|---|---|
| **Strict binary accuracy** (`extent != "none"` vs GEE >= 8%) | **4 / 10** (40%) | **6 / 10** (60%) | **+20 pp** |
| **Early-onset flooded recall** (5 flooded communes) | 1 / 5 (20%) | **2 / 5** (40%) | **2x recall** |
| **Dry specificity** (5 dry communes) | 3 / 5 (60%) | **4 / 5** (80%; **4 / 4** on `ADVISORY`) | **+20 pp** |
| **Positive precision** (`extent != "none"`) | 1 / 3 (33%) | **2 / 3** (67%) | **+34 pp** |
| **Sycophancy check** (`DANGER` scenes disagreed with) | 4 / 5 | 3 / 5 | Confirms genuine blind vision |

## Supplementary peak-flood sensitivity check (2026-09-16, v3 RGB)

We also ran two peak-flood scenes (`scene_date=2026-09-16&replay_tier=DANGER`) on `00007-dod` to verify behavior once inundation moves past early onset:

| Code | Commune | Sep 16 GEE SAR % | v3 blind extent | v3 blind band | v3 quadrants | Agreement | Confidence |
|---|---|---|---|---|---|---|---|
| `081307` | Akrey Ksat | 37.28% | `moderate` | `10-25%` | `["south", "southeast", "northeast"]` | `consistent` | `high` |
| `080407` | Leuk Daek | 49.23% | `widespread` | `>25%` | `["south", "southeast", "southwest"]` | `consistent` | `high` |

## Engineering takeaway and demo framing

1. **Standard SAR visualization helped cleanly without breaking blindness.** Switching from two raw monochrome PNGs to a multi-temporal RGB composite (`R=dry, G=recent, B=recent`) with a `-22..-4 dB` stretch and a 2 px yellow commune outline raised strict August 23 agreement from **4/10 to 6/10**, doubled early-onset recall (`1/5` -> `2/5`), and achieved **4/4 high-confidence true negatives** across the dry `ADVISORY` communes.
2. **This validates why Gemini never sets the risk tier.** Even with RGB change compositing, blind visual inspection on 512 px radar thumbnails still misses subtle 8% to 14% onset flooding on 3 of 5 communes, whereas deterministic MRC gauge physics plus the 1.5 m elevation gate achieves 94/100 recall, 6.0% false alarm rate, and a 10.0-day median lead. Blind Gemini SAR stays strictly **experimental and advisory-only**.
3. **Locked presentation framing (below 7/10 pre-committed rule):** Present blind SAR honestly as an experimental advisory check, citing the real iterative A/B progression (**4/10 monochrome -> 6/10 with multi-temporal RGB + commune outline** on August 23 onset, rising to crisp `moderate`/`widespread` directional agreement at 37% to 49% peak inundation on September 16).
4. **Act 2 live demo replay choice (all warm in `v3` Firestore cache):**
   - `080407` Leuk Daek (`?scene_date=2026-08-23&replay_tier=DANGER`): `localized`, `2-10%`, `["south"]`, `consistent`, `high` confidence.
   - `080408` Pou Ban (`?scene_date=2026-08-23&replay_tier=DANGER`): `localized`, `2-10%`, `["northwest", "north", "center"]`, `consistent`, `medium` confidence.
   - `081307` Akrey Ksat (`?scene_date=2026-09-16&replay_tier=DANGER`): `moderate`, `10-25%`, `["south", "southeast", "northeast"]`, `consistent`, `high` confidence.
