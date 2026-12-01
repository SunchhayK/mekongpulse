# Backtest: replaying real river levels through the risk engine

Status on 1 Dec 2026: the harness is built and tested, and it has replayed four real windows of MRC gauge data. **No hit rate, false-alarm rate or lead time has been measured yet**, because we have no commune-level ground truth (which communes flooded, and on what day). Do not quote a hit rate in the pitch. The partial results below are real and can be quoted with their caveats.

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

## Partial results (real data, not scored)

Run outputs are in `docs/evidence/backtest-runs/`. Gauges replayed cover 1,157 of 1,661 communes for the wet seasons and 1,423 for November 2026.

| Window | Gauge days at or above alarm | Communes that reached Warning+ at least once | ...of which Danger | Warning+ communes driven only by the elevation rule |
| --- | --- | --- | --- | --- |
| Wet season 2022 (1 Jun to 31 Oct) | 0 on all 7 gauges | 202 | 189 | 202 of 202 |
| Wet season 2024 | 0 on all 7 gauges | 204 | 184 | 204 of 204 |
| Wet season 2026 | 3 (Stung Treng only, peak 10.86 m on 22 Aug vs 10.70 m alarm) | 231 | 136 | 191 of 231 |
| 1 Nov to 1 Dec 2026 (dry season) | 0 on all 10 gauges | 57 | 25 | 25 of 57 (the other 32 came from a 2.8 m one-day jump at Siempang on 10 to 11 Nov) |

What this tells us, plainly:

1. **Mainstream gauges rarely cross alarm.** In three recent wet seasons the seven mainstream gauges crossed their alarm stage on 3 days in total. Yet NCDM reported 152,386 ha of farmland affected in 2022, and the 2026 floods hit Battambang, Pursat, Siem Reap and Kampong Thom (news reports, Sep to Oct 2026). Most of that damage never showed up as an alarm crossing on these gauges, so a river-only replay cannot see it. The rain rules and the western gauges (Kamrieng, Phnom Koy) carry that load, and neither is in the replay yet.
2. **The elevation rule produces most Warning+ calls.** It compares the gauge water surface with a 90 m DEM point for the commune. In November 2026, with every gauge 4 to 11 m below alarm, it still put 25 communes at Danger. The live API showed the same thing on 1 Dec 2026 at 04:51 UTC: 8 Danger communes, all from this rule. That is the dry-season false alarm.
3. **The fix on the concurrent branch helps.** Gating the elevation rule on "river within 1.5 m of alarm" would have removed all 25 November elevation-only communes, 72 of 191 in the 2026 wet season, 25 of 204 in 2024, and none in 2022 (every 2022 commune the rule flagged was flagged on at least one day when its gauge was within 1.5 m of alarm; the gate trims days, not communes). These counts are from an ad-hoc rerun that applied the gate to the replayed drivers, not from the merged code. Rerun the harness after that branch merges.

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
