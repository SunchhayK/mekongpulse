# Backtest: replaying real river levels through the risk engine

Status on 1 Dec 2026: the harness is built, tested, and **scored on the 2026 wet season (`2026-06-01` to `2026-10-31`) against commune-level Sentinel-1 SAR flood ground truth** (1,157 replayed communes, cross-checked against UN FAO EVE district-level exceptional flood exposure). All replay runs below use the merged `SpatialRiskClassifier` with the `1.5 m` elevation-gate fix (`ELEVATION_ESCALATION_ALARM_MARGIN_M = 1.5`). No official NCDM commune-by-commune affected list has been obtained yet; quote the scores below as **Sentinel-1 SAR backtest results (river-stage + elevation rules only, no rain/forecast replay)**.

## What the harness does

- `projects/shared/src/mekong_shared/backtest.py` holds the scoring (pure functions), the daily replay over the production `SpatialRiskClassifier`, a parser for MRC's flood-forecasting page, and an adapter into `verification.py` so a backtest can be cross-checked against the production calibration path.
- `projects/scripts/backtest.py` fetches data and runs replays.
- Tests: `projects/shared/tests/test_backtest.py` (10 tests, scoring checked on a 5-commune fixture).

Scoring, per minimum tier (Advisory+, Warning+, Danger+):

| Term | Definition |
| --- | --- |
| Hit | A flooded commune reached the tier on some day in the 14 days up to and including its flood date |
| Lead time | Flood date minus the first day the tier was reached inside that window, in days |
| Miss | A flooded commune with no such day |
| False alarm | A commune that reached the tier but is not in the ground-truth list |
| Hit rate | Hits / flooded communes that were replayed |
| False-alarm ratio | False alarms / communes that reached the tier |
| False-alarm rate | False alarms / replayed communes that did not flood |

Communes in the ground truth with no gauge data are counted separately (`truth_not_replayed`), not silently dropped.

Limits of the replay, stated up front:

- Weather is not replayed, so the rain rules never fire. The score covers the river-stage and elevation rules only.
- One level per gauge per day. Rate of rise is the day-over-day change divided by 24 hours, which is smoother than the live 3-hour rate, so the rapid-rise rule fires less often than in production.
- GloFAS and Flood Hub forecasts are not replayed.

## Real data we could get

| Source | What it gives | Coverage |
| --- | --- | --- |
| MRC flood forecasting page, `https://ffw.mrcmekong.org/fetchwet_new.php?StCode=<code>` (public, no key) | One water level per day, 1 Jun to 31 Oct, for each year back to 1992 (some gaps; 0.00 marks missing) | 7 of our 11 gauges: Stung Treng, Kratie, Kompong Cham, Neak Luong, Prek Kdam, Chaktomuk (as "Phnom Penh Bassac"), Koh Khel |
| MRC telemetry API, `/time-series/telemetry/recent/measurement/<id>` (the endpoint `mrc.py` already uses) | 15-minute readings for the last ~30 days | 10 of 11 gauges answered on 1 Dec 2026; Kampong Luong (020106) returned no data |
| MRC telemetry API, historical paths | Nothing. Every non-"recent" path we tried returned HTTP 401 | n/a |

Checks on the FFW series: the alarm and flood stages it reports match `projects/data/stations.json` for all 7 gauges, and its 31 Oct 2026 values sit within 0.1 m of the telemetry feed's 1 Nov readings (same datum). Its 2022 peaks (Stung Treng 9.85 m on 1 Oct, Kratie 20.54 m, Kompong Cham 13.81 m) match the MRC 2022 seasonal report figures already cited in `research/cambodia-context.md` §7.

## Replay counts (merged elevation-gate classifier)

Run outputs are in `docs/evidence/backtest-runs/`. Gauges replayed cover 1,157 of 1,661 communes for the wet seasons and 1,423 for November 2026.

| Window | Gauge days at or above alarm | Communes that reached Warning+ at least once | ...of which Danger | Notes |
| --- | --- | --- | --- | --- |
| Wet season 2022 (1 Jun to 31 Oct) | 0 on all 7 gauges | 202 | 189 | Mainstream stayed within 1.5 m of alarm at peak |
| Wet season 2024 | 0 on all 7 gauges | 179 | 166 | Down from 204 / 184 before elevation gate |
| Wet season 2026 | 3 (Stung Treng only, peak 10.86 m on 22 Aug vs 10.70 m alarm) | 159 | 100 | Down from 231 / 136 before elevation gate |
| 1 Nov to 1 Dec 2026 (dry season) | 0 on all 10 gauges | 32 | 0 | **0 Danger** (down from 25 before elevation gate); all 32 Warning came from a 2.8 m one-day jump at Siempang on 10–11 Nov |

## Scored 2026 wet-season backtest (Sentinel-1 SAR ground truth)

### Ground-truth construction (pre-registered threshold)

Generated with `projects/scripts/build_sar_ground_truth.py` over all 1,157 communes covered by the 7 MRC FFW mainstream gauges (`2026-06-01` to `2026-10-31`, 13 twelve-day Sentinel-1 repeat-cycle windows, 60 m reduction over MEF commune polygons / 3 km centroid buffers for the 97 boundaryless communes):

- **Flood pixel mask** (exact production formula in `projects/shared/src/mekong_shared/earth_engine.py`): `COPERNICUS/S1_GRD` (`IW`, `VV`, 30 m circular focal median), dry-season baseline `2026-01-01` to `2026-04-15` median, excluding `JRC/GSW1_4/GlobalSurfaceWater` (`occurrence >= 75`), flagging pixels with `win_vv < -16.0 dB` and `(dry_vv - win_vv) > 2.5 dB`.
- **Pre-registered commune threshold** (already committed in `projects/analytics/gee_sar_verify.py` before inspecting backtest scores): `flood_fraction >= 0.08` (≥ 8% of commune area newly inundated). A commune's `flood_date` is the inclusive end date of the first 12-day window reaching ≥ 8%.
- **Resulting truth sets** (saved in `docs/evidence/backtest-runs/`):
  - `truth-sentinel1-2026.csv`: **369 of 1,157** communes reached ≥ 8% newly inundated area (sensitivity: 457 at ≥ 5%, 288 at ≥ 15%). First-flood onset peaks in August (187) and September (108) — 80% of all flooded communes. Top provinces: Kandal (83), Prey Veng (62), Kampong Cham (61), Takeo (52), Kratie (26), Kampong Chhnang (22), Tboung Khmum (21).
  - `truth-sentinel1-fao-exceptional-2026.csv`: **328 of those 369** communes (88.9%) sit in districts where UN FAO EVE (`khm_fao_eve_flood_exposure_adm2.csv` on HDX, dekadal through 20 Nov 2026) independently recorded ≥ 5% *exceptional* (above-normal) flood area during Jun–Oct 2026.

### Scores (`2026-06-01` to `2026-10-31`, `max_lead_days = 14`)

Full Sentinel-1 SAR truth (`scored-2026-sentinel1.json`, `n = 1,157` replayed, `369` flooded):

| Min tier | Hits / Flooded | Hit rate | Warned | False alarms | False-alarm ratio | False-alarm rate | Median lead |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ADVISORY+ | 271 / 369 | 73.4% | 928 | 584 | 62.9% | 74.1% | 12.0 days |
| WARNING+ | 45 / 369 | 12.2% | 159 | 58 | 36.5% | 7.4% | 10.0 days |
| **DANGER+** | **45 / 369** | **12.2%** | **100** | **6** | **6.0%** | **0.8%** | **10.0 days** |

FAO-EVE-exceptional cross-checked subset (`scored-2026-sentinel1-fao-exceptional.json`, `n = 1,157` replayed, `328` flooded):

| Min tier | Hits / Flooded | Hit rate | Warned | False alarms | False-alarm ratio | False-alarm rate | Median lead |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ADVISORY+ | 238 / 328 | 72.6% | 928 | 618 | 66.6% | 74.6% | 12.0 days |
| WARNING+ | 28 / 328 | 8.5% | 159 | 77 | 48.4% | 9.3% | 10.0 days |
| DANGER+ | 28 / 328 | 8.5% | 100 | 25 | 25.0% | 3.0% | 10.0 days |

`verification.py` cross-check (`WARNING+`, 14-day match window): `precision = 1.0` (0 negative field reports in synthetic truth), `recall = 10.3%` (`38 TP`, `331 FN`) on full Sentinel-1 truth; `recall = 6.4%` (`21 TP`, `307 FN`) on the FAO-EVE-exceptional subset.

### What this tells us, plainly

1. **High-severity (`DANGER`) alerts have very low false-alarm rates.** Across all 1,157 communes in the 2026 wet season, **94 of 100 communes escalated to `DANGER` actually flooded on Sentinel-1** (`6.0%` false-alarm ratio, `0.8%` false-alarm rate, `10.0`-day median lead time), and **75 of 100** were in UN FAO EVE exceptional-flood districts. In the November 2026 dry season, the merged `1.5 m` elevation gate produced **0 `DANGER` false alarms** (down from 25 before the fix).
2. **River-only replay misses rain-driven and early-onset flooding (`12.2%` `WARNING+`/`DANGER+` recall).** Six of the 7 mainstream gauges never crossed alarm stage in 2026 (only Stung Treng crossed on 3 days). Most 2026 flood damage was driven by monsoon rainfall, western tributaries (Battambang, Pursat, Siem Reap, Kampong Thom — outside the 7 FFW gauges), or early paddy ponding before the Mekong mainstream rose within 1.5 m of alarm (49 of the 94 flooded `DANGER` communes crossed 8% SAR inundation more than 14 days before or earlier than their river-stage `DANGER` trigger). In production, Open-Meteo rain + soil saturation rules and GloFAS/Flood Hub forecasts handle those events, but they are not replayed here.
3. **Sentinel-1 caveat.** Comparing wet-season SAR against a Jan–Apr dry-season baseline detects all newly inundated surface water (including seasonal flooded rice paddies), though 88.9% of flagged communes also sit in FAO-EVE-confirmed exceptional-flood districts. Obtaining an official NCDM/PRISM affected-commune list remains useful as a human-impact cross-check.

### Preprocessing audit & reproducible notebook

Full data-quality checks and exported 300 DPI charts live in `docs/evidence/notebooks/mekongpulse_2026_evaluation.ipynb` and `docs/evidence/figures/`:

- **Domain cleaning (`risk.py` parity):** 229 of the 1,157 FFW-mapped communes (140 coastal + 89 beyond 80 km) are explicitly excluded from river-stage rules in `risk.py`. Restricting to the active `<=50 km` DEM water-surface corridor (`n = 723`, 306 SAR-flooded) raises `ADVISORY+` hit rate to **78.4%** (`240/306`), lowers `WARNING+` FAR to **28.9%**, and keeps `DANGER+` at **94.0% spatial precision** (`6.0%` FAR, `1.4%` false-alarm rate, `10.0`-day median lead).
- **MRC FFW gap check:** Linearly interpolating the 3 missing dates (`2026-09-04`, `2026-09-23`, `2026-10-01`) across all 7 stations produced **identical** hit, warned, false-alarm, and median-lead counts at every tier.
- **Exported figures:** `01_data_cleaning_and_domain_audit.png`, `02_hydrograph_vs_sentinel1_wave_2026.png`, `03_backtest_scores_and_elevation_gate.png`, `04_danger_alert_timing_and_provinces.png`, and `05_gemini_advisor_eval_audit.png`.

## River only vs River + Rain (2026 wet season)

**No thresholds, margins, or rules in `risk.py` were changed for this run.** The exact production `SpatialRiskClassifier` rules were scored against the same two ground-truth CSVs (`truth-sentinel1-2026.csv` and `truth-sentinel1-fao-exceptional-2026.csv`) over `2026-06-01` to `2026-10-31` (`n = 1,157` communes, `max_lead_days = 14`).

Weather replay setup (`projects/scripts/backtest_rain.py`, cached outside the repo): Open-Meteo Historical Archive daily `precipitation_sum` and hourly soil moisture (`soil_moisture_0_to_7cm`, `soil_moisture_7_to_28cm`) for the 20 provinces covering the FFW-mapped communes (`2026-05-24` to `2026-11-08`, `Asia/Phnom_Penh`). Forward 48h (`[day, day+1]`) and 7d (`[day, day+6]`) sums are built from realized archive rainfall — a perfect-foresight proxy that represents an upper bound on forecast-driven rain skill relative to operational NWP forecasts.

Full Sentinel-1 SAR truth (`369` flooded; `scored-2026-sentinel1.json` vs `scored-2026-sentinel1-river-rain.json`):

| Min tier | Mode | Hits / Flooded | Hit rate | Warned | False alarms | False-alarm ratio | False-alarm rate | Median lead |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ADVISORY+ | River only | 271 / 369 | 73.4% | 928 | 584 | 62.9% | 74.1% | 12.0 days |
| ADVISORY+ | River + Rain | 285 / 369 | 77.2% | 1,157 | 788 | 68.1% | 100.0% | 12.0 days |
| WARNING+ | River only | 45 / 369 | 12.2% | 159 | 58 | 36.5% | 7.4% | 10.0 days |
| WARNING+ | River + Rain | 49 / 369 | 13.3% | 283 | 150 | 53.0% | 19.0% | 10.0 days |
| **DANGER+** | **River only** | **45 / 369** | **12.2%** | **100** | **6** | **6.0%** | **0.8%** | **10.0 days** |
| **DANGER+** | **River + Rain** | **45 / 369** | **12.2%** | **100** | **6** | **6.0%** | **0.8%** | **10.0 days** |

FAO-EVE-exceptional cross-checked subset (`328` flooded; `scored-2026-sentinel1-fao-exceptional.json` vs `scored-2026-sentinel1-fao-exceptional-river-rain.json`):

| Min tier | Mode | Hits / Flooded | Hit rate | Warned | False alarms | False-alarm ratio | False-alarm rate | Median lead |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ADVISORY+ | River only | 238 / 328 | 72.6% | 928 | 618 | 66.6% | 74.6% | 12.0 days |
| ADVISORY+ | River + Rain | 249 / 328 | 75.9% | 1,157 | 829 | 71.7% | 100.0% | 12.0 days |
| WARNING+ | River only | 28 / 328 | 8.5% | 159 | 77 | 48.4% | 9.3% | 10.0 days |
| WARNING+ | River + Rain | 32 / 328 | 9.8% | 283 | 170 | 60.1% | 20.5% | 8.0 days |
| DANGER+ | River only | 28 / 328 | 8.5% | 100 | 25 | 25.0% | 3.0% | 10.0 days |
| DANGER+ | River + Rain | 28 / 328 | 8.5% | 100 | 25 | 25.0% | 3.0% | 10.0 days |

Plain interpretation: adding province-level rainfall and soil moisture nudges `WARNING+` recall from `12.2%` to `13.3%` (+4 hits on full Sentinel-1; `8.5%` to `9.8%` on FAO-EVE-exceptional) and `ADVISORY+` from `73.4%` to `77.2%`, at the cost of raising `WARNING+` false-alarm ratio from `36.5%` to `53.0%` (`19.0%` FA rate) and triggering `ADVISORY+` on all 1,157 communes at least once during the 5-month monsoon. `DANGER+` is completely unchanged (`12.2%` recall, `6.0%` FAR, `0.8%` FA rate, `10.0`-day median lead).

## Data gap and exact steps to close it

The missing piece is ground truth: a list of `commune_code,flood_date,source` rows. Options, best first:

1. **NCDM / PCDM affected-commune lists for Sep to Oct 2026.** NCDM reported 255 communes in 10 provinces as of 29 Sep 2026 (World Vision SitRep #2, cited in `research/gov-workflow.md`), but the commune names are not public. Ask NCDM or the HRF/WFP PRISM team for the commune list with first-affected dates. PRISM supports export (`research/gov-workflow.md` §1).
2. **Sentinel-1 flood extent.** Run `projects/analytics/gee_sar_verify.py` (needs the Earth Engine service account) for each 12-day Sentinel-1 pass over Sep to Oct 2026, and mark a commune flooded on the first pass where flooded area exceeds a threshold the team picks and writes down before looking at results.
3. **Field reports** from the bot and web (`/report`). These feed `verification.py` already; there are too few today to score.

Then run (from the repo root):

```bash
cd projects/shared
uv run python ../scripts/backtest.py fetch-ffw --years 2022 2024 2025 2026 --out /tmp/ffw_levels.csv
# truth.csv columns: commune_code,flood_date,source  (one row per flooded commune)
uv run python ../scripts/backtest.py run --levels /tmp/ffw_levels.csv \
    --start 2026-09-01 --end 2026-10-31 --truth /path/to/truth.csv \
    --max-lead-days 14 --json ../../docs/evidence/backtest-runs/scored-2026.json
```

The output has `scores.ADVISORY`, `scores.WARNING` and `scores.DANGER` with hit rate, false-alarm ratio and rate, and median lead days, plus `verification_py` precision and recall from the production scorer.

For the dry-season window, `fetch-recent` pulls the last 30 days from the live telemetry API:

```bash
uv run python ../scripts/backtest.py fetch-recent --out /tmp/recent_levels.csv
uv run python ../scripts/backtest.py run --levels /tmp/recent_levels.csv --start 2026-11-01 --end 2026-12-01
```

Licensing note: we fetch MRC data at run time and commit only derived counts. We have not found MRC's terms for redistributing the raw FFW series, so the raw CSV stays out of the repo until someone checks (UNSUPPORTED: MRC redistribution terms).
