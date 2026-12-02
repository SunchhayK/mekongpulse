# Backtest: replaying real river levels through the risk engine

Status on 1 Dec 2026: the harness is built, tested, and **scored on the 2026 wet season (`2026-06-01` to `2026-10-31`) against commune-level Sentinel-1 SAR flood ground truth** (1,157 replayed communes, cross-checked against UN FAO EVE district-level exceptional flood exposure). All replay runs below use the merged `SpatialRiskClassifier` with the `1.5 m` elevation-gate fix (`ELEVATION_ESCALATION_ALARM_MARGIN_M = 1.5`). No official NCDM commune-by-commune affected list has been obtained yet; quote the scores below as **Sentinel-1 SAR backtest results (river-stage + elevation rules only, no rain/forecast replay)**.

## What the harness does

- `projects/shared/src/mekong_shared/backtest.py` holds the scoring (pure functions), the daily replay over the production `SpatialRiskClassifier`, a parser for MRC's flood-forecasting page, and an adapter into `verification.py` so a backtest can be cross-checked against the production calibration path.
- `projects/scripts/backtest.py` fetches data, runs replays, and compares against pre-registered baselines (`compare-baselines`).
- Tests: `projects/shared/tests/test_backtest.py` (19 tests: scoring on a 5-commune fixture, CSI/precision, the early vs post-onset split, and all three baselines including a zero-lookahead check).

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
| Precision (strict) | Hits / communes that reached the tier (only in-window early warnings count as correct) |
| Spatial precision | (Hits + post-onset confirmed) / communes that reached the tier |
| CSI | Critical Success Index = hits / (hits + false alarms + misses), i.e. TP / (TP + FP + FN) |
| F1 | Harmonic mean of strict precision and hit rate |
| Early warning (pre-flood) | Same as a hit: tier reached 0 to 14 days before the SAR onset date |
| Post-onset confirmed (`OBSERVED`) | Flooded commune that reached the tier only after its SAR onset date (water already visible). Counted as a miss for hit rate and CSI |
| Early outside window | Flooded commune that reached the tier only more than 14 days before onset. Also a miss |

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
2. **River-only replay misses rain-driven and early-onset flooding (`12.2%` `WARNING+`/`DANGER+` recall).** Six of the 7 mainstream gauges never crossed alarm stage in 2026 (only Stung Treng crossed on 3 days). Most 2026 flood damage was driven by monsoon rainfall, western tributaries (Battambang, Pursat, Siem Reap, Kampong Thom — outside the 7 FFW gauges), or early paddy ponding before the Mekong mainstream rose within 1.5 m of alarm (49 of the 94 flooded `DANGER` communes reached `DANGER` only after SAR already showed ≥ 8% inundation; 0 were flagged too early — see the two-tier split below). In production, Open-Meteo rain + soil saturation rules and GloFAS/Flood Hub forecasts handle those events, but they are not replayed here.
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

## Two-tier confirmation and pre-registered baselines (2026 wet season)

Baselines were fixed in code (`projects/shared/src/mekong_shared/backtest.py`) before their scores were computed, and scored with the same `score_backtest` over the same 1,157 replayed communes, `2026-06-01` to `2026-10-31`, `max_lead_days = 14`. Each baseline emits a binary WARNING/NORMAL flag per commune-day:

- **Raw MRC alarm**: flags a commune on days its nearest gauge's daily level is at or above `alarm_stage_m`. No elevation, rise-rate, rain, or watershed rules.
- **Seasonal calendar**: flags every river-watershed commune (non-coastal, ≤ 80 km from its gauge, the domain `risk.py` applies river rules to; 928 of 1,157) on every day from 1 Aug to 30 Sep.
- **Province persistence**: flags a commune on day `d` if any commune in the same province had a SAR onset `f` with `f < d <= f + 12` (one Sentinel-1 repeat cycle). It reads only truth dates strictly before `d` (zero lookahead, unit-tested). It is an upper bound for a purely SAR-reactive system: it assumes onset dates are known the day after the 12-day window closes, with no processing delay.

Reproduce (raw levels go to `/tmp`, never the repo):

```bash
cd projects/shared
uv run python ../scripts/backtest.py compare-baselines --levels /tmp/ffw_levels.csv \
    --start 2026-06-01 --end 2026-10-31 \
    --truth ../../docs/evidence/backtest-runs/truth-sentinel1-2026.csv \
    --json ../../docs/evidence/backtest-runs/baselines-2026-sentinel1.json
```

Full Sentinel-1 SAR truth (`baselines-2026-sentinel1.json`, `369` flooded of `1,157`). MekongPulse rows are river-only replay:

| System | Hits / Flooded | Hit rate | Warned | False alarms | FAR | FA rate | Precision | Spatial precision | CSI | F1 | Median lead | Early / post-onset / outside |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| MekongPulse ADVISORY+ | 271 / 369 | 73.4% | 928 | 584 | 62.9% | 74.1% | 29.2% | 36.6% | 0.284 | 0.418 | 12.0 d | 271 / 69 / 4 |
| MekongPulse WARNING+ | 45 / 369 | 12.2% | 159 | 58 | 36.5% | 7.4% | 28.3% | 62.3% | 0.105 | 0.171 | 10.0 d | 45 / 54 / 2 |
| **MekongPulse DANGER+** | **45 / 369** | **12.2%** | **100** | **6** | **6.0%** | **0.8%** | **45.0%** | **94.0%** | **0.120** | **0.192** | **10.0 d** | **45 / 49 / 0** |
| Raw MRC alarm | 0 / 369 | 0.0% | 82 | 79 | 96.3% | 10.0% | 0.0% | 1.2% | 0.000 | 0.000 | n/a | 0 / 1 / 2 |
| Seasonal calendar (Aug–Sep) | 288 / 369 | 78.0% | 928 | 584 | 62.9% | 74.1% | 31.0% | 36.6% | 0.302 | 0.444 | 14.0 d* | 288 / 52 / 4 |
| Province persistence (12 d) | 302 / 369 | 81.8% | 996 | 627 | 63.0% | 79.6% | 30.3% | 37.0% | 0.303 | 0.443 | 14.0 d* | 302 / 67 / 0 |

FAO-EVE-exceptional subset (`baselines-2026-sentinel1-fao-exceptional.json`, `328` flooded):

| System | Hits / Flooded | Hit rate | Warned | False alarms | FAR | FA rate | Precision | Spatial precision | CSI | F1 | Median lead | Early / post-onset / outside |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| MekongPulse ADVISORY+ | 238 / 328 | 72.6% | 928 | 618 | 66.6% | 74.6% | 25.6% | 33.0% | 0.252 | 0.379 | 12.0 d | 238 / 68 / 4 |
| MekongPulse WARNING+ | 28 / 328 | 8.5% | 159 | 77 | 48.4% | 9.3% | 17.6% | 50.3% | 0.069 | 0.115 | 10.0 d | 28 / 52 / 2 |
| MekongPulse DANGER+ | 28 / 328 | 8.5% | 100 | 25 | 25.0% | 3.0% | 28.0% | 75.0% | 0.079 | 0.131 | 10.0 d | 28 / 47 / 0 |
| Raw MRC alarm | 0 / 328 | 0.0% | 82 | 82 | 100.0% | 9.9% | 0.0% | 0.0% | 0.000 | 0.000 | n/a | 0 / 0 / 0 |
| Seasonal calendar (Aug–Sep) | 255 / 328 | 77.7% | 928 | 618 | 66.6% | 74.6% | 27.5% | 33.0% | 0.270 | 0.406 | 14.0 d* | 255 / 51 / 4 |
| Province persistence (12 d) | 265 / 328 | 80.8% | 936 | 608 | 65.0% | 73.3% | 28.3% | 35.0% | 0.283 | 0.419 | 14.0 d* | 265 / 63 / 0 |

\* A baseline that is already on when the 14-day window opens scores the maximum 14-day lead; that is an artifact of the window cap, not forecast skill.

Plain reading:

1. **Two-tier split at `DANGER+`: 45 early-warned (1 to 14 days before SAR onset) + 49 confirmed on or after onset (`OBSERVED`) = 94 of 100 `DANGER` communes flooded; 0 were flagged too early.** Only the 45 count as hits. Quote "94% spatial precision" and "45% early-warning precision" together, never the first alone.
2. **Naive baselines beat MekongPulse on recall and CSI.** The seasonal calendar (CSI 0.302) and province persistence (0.303) both edge out MekongPulse `ADVISORY+` (0.284) and far exceed `WARNING+`/`DANGER+` (0.105 / 0.120). SAR onsets cluster in August–September and by province, so "flag the whole corridor in peak season" catches most of them. Do not claim MekongPulse out-detects simple baselines.
3. **Where MekongPulse wins is precision at high severity.** `DANGER+` has a 6.0% false-alarm ratio and 0.8% false-alarm rate; every baseline sits at 63–96% FAR, and the two high-recall baselines flag 74–80% of non-flooded communes. Raw alarm-stage triggering is useless in 2026 (0 hits, 79 of 82 flagged communes never flooded) because the mainstream barely reached alarm.

### Controlled pluvial-decouple experiment (script-only, `risk.py` unchanged)

Question: if the pluvial rules in `risk.py` that are gated on `river_near_1_5m` (`max 24h rain >= 80 mm` within 7 days, and `7d rain >= 180 mm`, ×0.85 when saturated) escalated to `WARNING` regardless of river level, would scores improve? `projects/scripts/backtest_rain.py --decouple-pluvial {flash,flash_7d}` wraps the production classifier and lifts a commune to at least `WARNING` when the chosen rule fires. Same Open-Meteo archive and FFW levels as the River + Rain run.

| Truth | Mode | WARNING+ hits / flooded | Hit rate | Warned | False alarms | FAR | FA rate | Precision | CSI | F1 | Median lead |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Full SAR (369) | Production river + rain | 49 / 369 | 13.3% | 283 | 150 | 53.0% | 19.0% | 17.3% | 0.094 | 0.150 | 10.0 d |
| Full SAR (369) | Decouple `flash` | 49 / 369 | 13.3% | 283 | 150 | 53.0% | 19.0% | 17.3% | 0.094 | 0.150 | 10.0 d |
| Full SAR (369) | Decouple `flash_7d` | 53 / 369 | 14.4% | 495 | 320 | 64.7% | 40.6% | 10.7% | 0.077 | 0.123 | 10.0 d |
| FAO-EVE (328) | Production river + rain | 32 / 328 | 9.8% | 283 | 170 | 60.1% | 20.5% | 11.3% | 0.064 | 0.105 | 8.0 d |
| FAO-EVE (328) | Decouple `flash` | 32 / 328 | 9.8% | 283 | 170 | 60.1% | 20.5% | 11.3% | 0.064 | 0.105 | 8.0 d |
| FAO-EVE (328) | Decouple `flash_7d` | 35 / 328 | 10.7% | 495 | 349 | 70.5% | 42.1% | 7.1% | 0.052 | 0.085 | 8.0 d |

`DANGER+` and `ADVISORY+` are identical in every mode (the wrapper only lifts to `WARNING`). Outputs: `scored-2026-sentinel1{,-fao-exceptional}-river-rain-decoupled-{flash,flash_7d}.json`.

- **`flash` is a no-op on this data.** No province-day in the Jun–Oct 2026 archive reached 80 mm (highest: 73.7 mm, Koh Kong, 25 Sep). The archive is sampled at one point per province, which smooths out local convective cells, so this run cannot say whether the 80 mm gate is right; it only says it never fired here.
- **`flash_7d` hurts.** It adds 4 hits (3 on FAO-EVE) for 170 (179) extra false alarms; CSI drops from 0.094 to 0.077 and the false-alarm rate doubles to 40.6%. On this evidence, **do not remove the `river_near_1_5m` gate from `risk.py`**.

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
