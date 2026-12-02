"""Backtest harness: scoring, replay, and MRC FFW parsing on small fixtures."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from mekong_shared.backtest import (
    DailyTier,
    GroundTruthFlood,
    compare_baselines,
    parse_ffw_wet_series,
    persistence_daily,
    raw_mrc_alarm_daily,
    replay_daily_levels,
    score_all_tiers,
    score_backtest,
    score_persistence_baseline,
    score_raw_mrc_alarm_baseline,
    score_seasonal_calendar_baseline,
    seasonal_calendar_daily,
    to_verification_inputs,
)
from mekong_shared.models import Commune, DailyWeatherPoint, RiskTier, WeatherSnapshot
from mekong_shared.stations import StationConfig
from mekong_shared.verification import compute_verification_summary

N, A, W, D = RiskTier.NORMAL, RiskTier.ADVISORY, RiskTier.WARNING, RiskTier.DANGER


def series(code: str, start_day: int, tiers: list[RiskTier]) -> list[DailyTier]:
    return [DailyTier(code, date(2026, 9, start_day + i), t) for i, t in enumerate(tiers)]


@pytest.fixture
def fixture_daily() -> list[DailyTier]:
    # Day index 0 = 1 Sep 2026. Five communes over 10 days.
    return (
        # Hit: WARNING on 3 Sep, DANGER on 5 Sep, flooded 7 Sep -> lead 4 d (WARNING), 2 d (DANGER)
        series("000001", 1, [N, N, W, W, D, D, D, D, D, D])
        # Miss: never above ADVISORY, flooded 6 Sep
        + series("000002", 1, [N, A, A, A, A, A, N, N, N, N])
        # False alarm: WARNING but never flooded
        + series("000003", 1, [N, N, N, W, W, N, N, N, N, N])
        # Quiet and dry: correct rejection
        + series("000004", 1, [N] * 10)
        # Late warning: first WARNING on flood day itself -> hit with lead 0
        + series("000005", 1, [N, N, N, N, N, N, N, W, W, N])
    )


@pytest.fixture
def fixture_truth() -> list[GroundTruthFlood]:
    return [
        GroundTruthFlood("000001", date(2026, 9, 7), "fixture"),
        GroundTruthFlood("000002", date(2026, 9, 6), "fixture"),
        GroundTruthFlood("000005", date(2026, 9, 8), "fixture"),
        # In the truth list but never replayed (no gauge mapping): reported, not scored
        GroundTruthFlood("999999", date(2026, 9, 5), "fixture"),
    ]


def test_warning_tier_hit_rate_false_alarms_and_lead(fixture_daily, fixture_truth):
    s = score_backtest(fixture_daily, fixture_truth, min_tier=W, max_lead_days=14)

    assert s.flooded == 3
    assert s.hits == 2
    assert s.misses == 1
    assert s.hit_rate == pytest.approx(2 / 3, abs=1e-4)
    assert s.warned == 3  # 000001, 000003, 000005
    assert s.false_alarms == 1  # 000003
    assert s.false_alarm_ratio == pytest.approx(1 / 3, abs=1e-4)
    assert s.non_flooded == 2  # 000003, 000004
    assert s.false_alarm_rate == pytest.approx(1 / 2, abs=1e-4)
    assert sorted(s.lead_days) == [0, 4]
    assert s.median_lead_days == 2.0
    assert s.truth_not_replayed == ["999999"]


def test_danger_tier_is_stricter(fixture_daily, fixture_truth):
    s = score_backtest(fixture_daily, fixture_truth, min_tier=D, max_lead_days=14)
    assert s.hits == 1
    assert s.lead_days == [2]
    assert s.false_alarms == 0
    assert s.false_alarm_ratio == 0.0


def test_advisory_tier_catches_the_quiet_miss(fixture_daily, fixture_truth):
    s = score_backtest(fixture_daily, fixture_truth, min_tier=A, max_lead_days=14)
    assert s.hits == 3
    assert s.hit_rate == 1.0
    assert sorted(s.lead_days) == [0, 4, 4]


def test_warning_outside_lead_window_is_a_miss_not_a_hit(fixture_truth):
    daily = series("000001", 1, [W] + [N] * 9)  # warned 1 Sep, flood 7 Sep
    s = score_backtest(daily, fixture_truth, min_tier=W, max_lead_days=3)
    assert s.hits == 0
    assert s.misses == 1
    assert s.false_alarms == 0  # a flooded commune is never counted as a false alarm


def test_empty_truth_yields_no_rates_but_counts_warnings(fixture_daily):
    s = score_backtest(fixture_daily, [], min_tier=W)
    assert s.flooded == 0
    assert s.hit_rate is None
    assert s.median_lead_days is None
    assert s.warned == 3
    assert s.false_alarms == 3


def test_score_all_tiers_keys(fixture_daily, fixture_truth):
    scores = score_all_tiers(fixture_daily, fixture_truth)
    assert list(scores) == [A, W, D]


def test_verification_adapter_matches_production_scoring(fixture_daily, fixture_truth):
    alerts, reports = to_verification_inputs(fixture_daily, fixture_truth)
    # One alert per upward crossing into WARNING+: 000001 (3 Sep), 000003 (4 Sep), 000005 (8 Sep)
    assert sorted((a.commune_id, a.dispatched_at.day) for a in alerts) == [
        ("000001", 3),
        ("000003", 4),
        ("000005", 8),
    ]
    summary = compute_verification_summary(alerts, reports, match_window_hours=14 * 24)
    assert summary.true_positives == 2
    assert summary.false_negatives == 2  # 000002 and the unreplayed 999999


FFW_SAMPLE = (
    '   [{date_gmt:"2026-06-01",AV_1980:1.76,2022:2.98,2024:1.08,2026:1.45,'
    'floodStage:10,alarmStage:9.5},'
    '{date_gmt:"2026-06-02",AV_1980:1.80,2022:2.95,2024:0.00,2026:1.34,'
    'floodStage:10,alarmStage:9.5},]'
)


def test_parse_ffw_wet_series_maps_years_and_drops_zero_gaps():
    out = parse_ffw_wet_series(FFW_SAMPLE)
    assert out[2022] == {date(2022, 6, 1): 2.98, date(2022, 6, 2): 2.95}
    assert out[2026] == {date(2026, 6, 1): 1.45, date(2026, 6, 2): 1.34}
    assert out[2024] == {date(2024, 6, 1): 1.08}  # 0.00 is the FFW missing-value marker
    assert "AV_1980" not in out and 1980 not in out


def _commune(code: str, elevation: float, distance_km: float = 5.0) -> Commune:
    return Commune(
        code=code,
        name_kh="ក",
        name_en=f"Test {code}",
        province_code="08",
        province_en="Kandal",
        ground_elevation_m=elevation,
        nearest_station_id="TEST01",
        distance_to_station_km=distance_km,
    )


def test_replay_uses_the_real_classifier_with_daily_rate():
    station = StationConfig(
        id="TEST01", name_en="Test", river="Bassac", lat=11.5, lng=105.0,
        alarm_stage_m=10.0, flood_stage_m=11.0,
    )
    levels = {
        "TEST01": {
            date(2026, 9, 1): 7.9,   # >2 m below alarm, no prior day -> NORMAL
            date(2026, 9, 2): 8.5,   # within 2 m of alarm, +0.025 m/h -> ADVISORY
            date(2026, 9, 3): 10.2,  # above alarm, +0.07 m/h (< pulse) -> WARNING
            date(2026, 9, 4): 11.3,  # above flood stage -> DANGER
            # 5 Sep missing: no row emitted
        }
    }
    daily = replay_daily_levels(
        [_commune("000001", elevation=20.0)],
        {"TEST01": station},
        levels,
        start=date(2026, 9, 1),
        end=date(2026, 9, 5),
    )
    assert [(d.day.day, d.tier) for d in daily] == [(1, N), (2, A), (3, W), (4, D)]


def test_replay_skips_communes_without_gauge_data():
    station = StationConfig(
        id="TEST01", name_en="Test", river="Bassac", lat=11.5, lng=105.0,
        alarm_stage_m=10.0, flood_stage_m=11.0,
    )
    orphan = _commune("000002", elevation=5.0).model_copy(update={"nearest_station_id": "NOPE"})
    daily = replay_daily_levels(
        [orphan], {"TEST01": station}, {"TEST01": {date(2026, 9, 1): 6.0}},
        start=date(2026, 9, 1), end=date(2026, 9, 1),
    )
    assert daily == []


def _weather(
    day: date,
    *,
    province_code: str = "08",
    rain48: float = 0.0,
    rain7d: float = 0.0,
    max24: float = 0.0,
    max24_7d: float | None = None,
    soil_pct: float = 25.0,
    deep_soil_pct: float | None = 25.0,
) -> WeatherSnapshot:
    return WeatherSnapshot(
        province_code=province_code,
        latitude=11.5,
        longitude=105.0,
        precipitation_48h_mm=rain48,
        precipitation_7d_mm=rain7d,
        max_rain_24h_mm=max24,
        max_rain_24h_7d_mm=max24 if max24_7d is None else max24_7d,
        soil_moisture_pct=soil_pct,
        deep_soil_moisture_pct=deep_soil_pct,
        fetched_at=datetime(day.year, day.month, day.day, 0, 0, tzinfo=timezone.utc),
        forecast_days=7,
        daily_forecast=[DailyWeatherPoint(forecast_date=day, precipitation_mm=max24)],
    )


def test_replay_with_weather_activates_production_rain_rules():
    station = StationConfig(
        id="TEST01", name_en="Test", river="Bassac", lat=11.5, lng=105.0,
        alarm_stage_m=10.0, flood_stage_m=11.0,
    )
    commune = _commune("000001", elevation=20.0)
    levels = {
        "TEST01": {
            date(2026, 9, 1): 6.0,  # calm river (>2m below alarm)
            date(2026, 9, 2): 6.0,  # calm river + 45mm/48h -> ADVISORY
            date(2026, 9, 3): 6.0,  # calm river + 220mm/7d saturated (>= 212.5) -> WARNING
            # 4 Sep missing so 5 Sep has rate=0.0 (no RIVER_PULSE)
            date(2026, 9, 5): 9.2,  # within 1m of alarm (ADVISORY river-only) + 65mm/48h -> WARNING
        }
    }

    river_only = replay_daily_levels(
        [commune],
        {"TEST01": station},
        levels,
        start=date(2026, 9, 1),
        end=date(2026, 9, 5),
    )
    assert [(d.day.day, d.tier) for d in river_only] == [(1, N), (2, N), (3, N), (5, A)]

    weather_by_province_day = {
        "08": {
            # 1 Sep omitted intentionally: falls back to None (NORMAL)
            date(2026, 9, 2): _weather(date(2026, 9, 2), rain48=45.0, rain7d=50.0, max24=30.0),
            date(2026, 9, 3): _weather(
                date(2026, 9, 3), rain48=20.0, rain7d=220.0, max24=20.0, deep_soil_pct=40.0
            ),
            date(2026, 9, 5): _weather(date(2026, 9, 5), rain48=65.0, rain7d=80.0, max24=40.0),
        }
    }
    with_rain = replay_daily_levels(
        [commune],
        {"TEST01": station},
        levels,
        start=date(2026, 9, 1),
        end=date(2026, 9, 5),
        weather_by_province_day=weather_by_province_day,
    )
    assert [(d.day.day, d.tier) for d in with_rain] == [(1, N), (2, A), (3, W), (5, W)]

    # Explicitly passing weather_by_province_day=None is identical to river-only
    explicit_none = replay_daily_levels(
        [commune],
        {"TEST01": station},
        levels,
        start=date(2026, 9, 1),
        end=date(2026, 9, 5),
        weather_by_province_day=None,
    )
    assert explicit_none == river_only


# --- precision / CSI / F1 and the early vs post-onset split -------------------


def test_precision_csi_f1_on_fixture(fixture_daily, fixture_truth):
    s = score_backtest(fixture_daily, fixture_truth, min_tier=W, max_lead_days=14)
    # hits=2, warned=3, false alarms=1, misses=1, flooded=3
    assert s.precision == pytest.approx(2 / 3, abs=1e-4)
    assert s.csi == pytest.approx(2 / (2 + 1 + 1), abs=1e-4)
    p, r = 2 / 3, 2 / 3
    assert s.f1 == pytest.approx(2 * p * r / (p + r), abs=1e-4)
    assert s.post_onset_confirmed == 0
    assert s.spatial_precision == pytest.approx(2 / 3, abs=1e-4)
    d = s.as_dict()
    assert d["csi"] == s.csi and d["precision"] == s.precision
    assert d["confirmation_split"]["early_warning_pre_flood"] == 2


def test_early_vs_post_onset_observed_split():
    truth = [
        GroundTruthFlood("000001", date(2026, 9, 10)),  # early warning, lead 3
        GroundTruthFlood("000002", date(2026, 9, 5)),  # flagged only after onset -> OBSERVED
        GroundTruthFlood("000003", date(2026, 9, 25)),  # flagged only >14 d before -> outside
        GroundTruthFlood("000004", date(2026, 9, 5)),  # never flagged -> plain miss
    ]
    daily = (
        series("000001", 1, [N] * 6 + [D] * 4)  # D from 7 Sep
        + series("000002", 1, [N] * 7 + [D] * 3)  # D from 8 Sep, onset 5 Sep
        + series("000003", 1, [D] + [N] * 9)  # D on 1 Sep, onset 25 Sep
        + series("000004", 1, [N] * 10)
        + series("000005", 1, [N, D] + [N] * 8)  # never flooded -> false alarm
    )
    s = score_backtest(daily, truth, min_tier=D, max_lead_days=14)
    assert (s.hits, s.post_onset_confirmed, s.early_outside_window) == (1, 1, 1)
    assert s.misses == 3  # post-onset and outside-window are still misses for recall/CSI
    assert s.warned == 4 and s.false_alarms == 1
    assert s.precision == pytest.approx(1 / 4, abs=1e-4)
    assert s.spatial_precision == pytest.approx(2 / 4, abs=1e-4)
    assert s.csi == pytest.approx(1 / (1 + 1 + 3), abs=1e-4)


def test_metrics_are_none_without_denominators():
    s = score_backtest([], [], min_tier=W)
    assert s.precision is None and s.spatial_precision is None
    assert s.csi is None and s.f1 is None


# --- pre-registered baselines -------------------------------------------------


def _station(sid: str = "TEST01", alarm: float = 10.0) -> StationConfig:
    return StationConfig(
        id=sid, name_en="Test", river="Bassac", lat=11.5, lng=105.0,
        alarm_stage_m=alarm, flood_stage_m=alarm + 1.0,
    )


def test_raw_mrc_alarm_flags_only_days_at_or_above_alarm():
    communes = [_commune("000001", elevation=1.0), _commune("000002", elevation=1.0)]
    levels = {"TEST01": {date(2026, 9, 1): 9.99, date(2026, 9, 2): 10.0, date(2026, 9, 4): 12.0}}
    daily = raw_mrc_alarm_daily(
        levels, communes, {"TEST01": _station()},
        start_date=date(2026, 9, 1), end_date=date(2026, 9, 4),
    )
    # Low ground (elevation rule would fire in production) is ignored; 3 Sep has no level.
    assert sorted((d.commune_code, d.day.day, d.tier) for d in daily) == [
        ("000001", 1, N), ("000001", 2, W), ("000001", 4, W),
        ("000002", 1, N), ("000002", 2, W), ("000002", 4, W),
    ]
    truth = [GroundTruthFlood("000001", date(2026, 9, 3))]
    s = score_raw_mrc_alarm_baseline(
        levels, communes, truth, {"TEST01": _station()},
        start_date=date(2026, 9, 1), end_date=date(2026, 9, 4),
    )
    assert (s.hits, s.lead_days, s.false_alarms) == (1, [1], 1)


def test_seasonal_calendar_fires_aug_sep_for_active_communes_only():
    communes = [_commune("000001", 5.0), _commune("000002", 5.0)]
    daily = seasonal_calendar_daily(
        communes, start_date=date(2026, 7, 30), end_date=date(2026, 10, 1),
        active_codes={"000001"},
    )
    fired = {(d.commune_code, d.day) for d in daily if d.tier is W}
    assert ("000001", date(2026, 7, 31)) not in fired
    assert ("000001", date(2026, 8, 1)) in fired
    assert ("000001", date(2026, 9, 30)) in fired
    assert ("000001", date(2026, 10, 1)) not in fired
    assert not any(code == "000002" for code, _ in fired)
    truth = [
        GroundTruthFlood("000001", date(2026, 8, 20)),
        GroundTruthFlood("000002", date(2026, 8, 20)),
    ]
    s = score_seasonal_calendar_baseline(
        communes, truth, start_date=date(2026, 7, 30), end_date=date(2026, 10, 1),
        active_codes={"000001"},
    )
    assert (s.hits, s.misses, s.lead_days) == (1, 1, [14])


def _prov_commune(code: str, province: str) -> Commune:
    return _commune(code, 5.0).model_copy(update={"province_code": province})


def test_persistence_flags_province_after_first_onset_with_zero_lookahead():
    communes = [
        _prov_commune("000001", "08"),
        _prov_commune("000002", "08"),
        _prov_commune("000003", "14"),
    ]
    truth = [
        GroundTruthFlood("000001", date(2026, 9, 5)),
        GroundTruthFlood("000002", date(2026, 9, 9)),
        GroundTruthFlood("000003", date(2026, 9, 20)),
    ]
    start, end = date(2026, 9, 1), date(2026, 9, 30)
    daily = persistence_daily(communes, truth, start_date=start, end_date=end, window_days=3)
    fired = {(d.commune_code, d.day.day) for d in daily if d.tier is W}
    # Onset 5 Sep fires province 08 on 6..8 Sep (never on the onset day itself).
    assert ("000002", 5) not in fired
    assert {("000002", 6), ("000002", 7), ("000002", 8)} <= fired
    # Province 14 is untouched by province 08 onsets.
    assert not any(code == "000003" and day < 21 for code, day in fired)

    # Zero lookahead: flags on or before day d depend only on truth strictly before d.
    for cutoff in range(1, 31):
        cut = date(2026, 9, cutoff)
        past_only = [t for t in truth if t.flood_date < cut]
        trimmed = persistence_daily(communes, past_only, start_date=start, end_date=cut, window_days=3)
        full = [d for d in daily if d.day <= cut]
        assert [(d.commune_code, d.day, d.tier) for d in trimmed if d.day == cut] == [
            (d.commune_code, d.day, d.tier) for d in full if d.day == cut
        ]

    s = score_persistence_baseline(communes, truth, start_date=start, end_date=end, window_days=3)
    # 000002 hit (flagged 6 Sep, onset 9 Sep); 000001 and 000003 are first in province -> post-onset
    assert s.hits == 1 and s.lead_days == [3]
    assert s.post_onset_confirmed == 2


def test_baselines_never_see_levels_after_the_day():
    communes = [_commune("000001", 5.0)]
    levels = {"TEST01": {date(2026, 9, 1): 9.0, date(2026, 9, 2): 11.0}}
    day1 = raw_mrc_alarm_daily(
        levels, communes, {"TEST01": _station()},
        start_date=date(2026, 9, 1), end_date=date(2026, 9, 1),
    )
    assert [d.tier for d in day1] == [N]


def test_compare_baselines_uses_the_replayed_universe(fixture_daily, fixture_truth):
    codes = ["000001", "000002", "000003", "000004", "000005", "777777"]
    communes = [_prov_commune(c, "08") for c in codes]
    levels = {"TEST01": {date(2026, 9, d): 9.0 for d in range(1, 11)}}
    out = compare_baselines(
        fixture_daily, communes, fixture_truth, levels, {"TEST01": _station()},
        start_date=date(2026, 9, 1), end_date=date(2026, 9, 10),
    )
    assert set(out) == {
        "mekongpulse_advisory", "mekongpulse_warning", "mekongpulse_danger",
        "raw_mrc_alarm", "seasonal_calendar", "persistence",
    }
    assert out["mekongpulse_warning"].hits == 2
    # 777777 is not in the replay, so no baseline scores it.
    assert all(s.replayed == 5 for s in out.values())
    assert out["raw_mrc_alarm"].warned == 0
    assert out["seasonal_calendar"].warned == 5  # 1-10 Sep is inside the Aug-Sep peak
