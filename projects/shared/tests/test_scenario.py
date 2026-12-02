"""What-if scenario simulator + harvest triage tests (real gazetteer, synthetic gauges)."""

from __future__ import annotations

import csv
import io
import time
from datetime import UTC, datetime

import pytest

from mekong_shared.models import (
    CommuneRisk,
    CropStage,
    CropType,
    RiskTier,
    StationSnapshot,
    WeatherSnapshot,
)
from mekong_shared.scenario import (
    RULE_TAG,
    build_harvest_triage,
    harvest_triage_to_csv,
    simulate_basin_scenario,
)

NOW = datetime(2026, 10, 16, 5, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def communes(gazetteer):
    return list(gazetteer.all_communes())


@pytest.fixture
def calm_stations(stations):
    """Every configured gauge 3m below alarm, flat: a quiet dry-season baseline."""
    return {
        sid: StationSnapshot(
            station_id=sid,
            name=cfg.name_en,
            river=cfg.river,
            level_m=cfg.alarm_stage_m - 3.0,
            alarm_stage_m=cfg.alarm_stage_m,
            flood_stage_m=cfg.flood_stage_m,
            rate_of_rise_m_per_hr=0.0,
            recorded_at=NOW,
        )
        for sid, cfg in stations.items()
    }


def _risk(code: str, tier: RiskTier, score: int, lead: int | None) -> CommuneRisk:
    return CommuneRisk(
        commune_code=code,
        commune_name_kh="ឃុំ",
        commune_name_en=f"C{code}",
        tier=tier,
        score=score,
        lead_time_hours=lead,
        station_id="014501",
        updated_at=NOW,
    )


# ---- harvest triage ---------------------------------------------------------


def test_triage_ranking_order():
    risks = [
        _risk("a", RiskTier.ADVISORY, 40, 2),
        _risk("b", RiskTier.WARNING, 70, None),
        _risk("c", RiskTier.WARNING, 75, 48),
        _risk("d", RiskTier.DANGER, 95, 24),
        _risk("e", RiskTier.WARNING, 70, 48),
        _risk("f", RiskTier.NORMAL, 15, 1),
        _risk("g", RiskTier.DANGER, 95, 6),
    ]
    items = build_harvest_triage([], risks)
    assert [i.commune_code for i in items] == ["g", "d", "c", "e", "b", "a"]
    assert [i.rank for i in items] == [1, 2, 3, 4, 5, 6]
    top = items[0]
    assert top.action_code == "EMERGENCY_HARVEST_ACCELERATION"
    assert top.action_title_kh == "ប្រមូលផលបន្ទាន់"
    assert top.urgency == "HIGH"
    assert top.crop_stage is CropStage.RIPENING
    assert top.provenance == ["[Gauge 014501]", RULE_TAG, "[Rule: AgriDecisionEngine]"]


def test_triage_min_tier_limit_and_crop():
    risks = [_risk(str(i), RiskTier.WARNING, 70, i) for i in range(10)]
    assert len(build_harvest_triage([], risks, limit=3)) == 3
    assert build_harvest_triage([], risks, min_tier=RiskTier.DANGER) == []
    veg = build_harvest_triage([], risks, crop_type=CropType.VEGETABLES, limit=1)
    assert veg[0].action_code != "EMERGENCY_HARVEST_ACCELERATION"


def test_triage_csv_export():
    items = build_harvest_triage(
        [],
        [_risk("x1", RiskTier.DANGER, 95, None), _risk("x2", RiskTier.WARNING, 70, 12)],
    )
    text = harvest_triage_to_csv(items)
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 2
    assert rows[0]["rank"] == "1" and rows[0]["commune_code"] == "x1"
    assert rows[0]["lead_time_hours"] == ""
    assert rows[0]["tier"] == "DANGER"
    assert rows[0]["action_title_kh"] == "ប្រមូលផលបន្ទាន់"
    assert (
        rows[0]["provenance"]
        == f"[Gauge 014501]; {RULE_TAG}; [Rule: AgriDecisionEngine]"
    )
    assert harvest_triage_to_csv([]).strip().split(",")[0] == "rank"


# ---- basin scenario ---------------------------------------------------------


def test_baseline_has_no_escalations(communes, calm_stations):
    result = simulate_basin_scenario(communes, calm_stations, {}, now=NOW)
    assert result.description == "Baseline (no overrides)"
    assert result.escalated_count == 0
    assert result.baseline_counts == result.scenario_counts
    assert result.communes_evaluated == len(result.scenario_risks) > 1500
    assert result.provenance_tags == [RULE_TAG]


def test_station_rise_by_name_escalates_its_communes(communes, calm_stations):
    result = simulate_basin_scenario(
        communes, calm_stations, {}, station_deltas_m={"stung treng": 4.0}, now=NOW
    )
    assert result.applied_station_deltas_m == {"014501": 4.0}
    assert result.escalated_count > 0
    assert "[Gauge 014501 Stung Treng]" in result.provenance_tags
    for d in result.top_escalations:
        assert d.scenario_tier.severity > d.baseline_tier.severity
        assert d.provenance[0] == "[Gauge 014501 Stung Treng]"
        assert d.provenance[-1] == RULE_TAG
    escalated = {d.commune_code for d in result.top_escalations}
    by_code = {c.code: c for c in communes}
    assert all(by_code[code].nearest_station_id == "014501" for code in escalated)
    jumps = [
        (d.scenario_tier.severity - d.baseline_tier.severity, d.scenario_score)
        for d in result.top_escalations
    ]
    assert jumps == sorted(jumps, reverse=True)
    assert (
        result.scenario_counts["WARNING"] + result.scenario_counts["DANGER"]
        > result.baseline_counts["WARNING"] + result.baseline_counts["DANGER"]
    )
    assert result.harvest_triage and result.harvest_triage[0].tier.at_least(
        RiskTier.WARNING
    )


def test_station_delta_by_id_matches_by_name(communes, calm_stations):
    a = simulate_basin_scenario(
        communes, calm_stations, {}, station_deltas_m={"014501": 4.0}, now=NOW
    )
    b = simulate_basin_scenario(
        communes, calm_stations, {}, station_deltas_m={"Stung Treng": 4.0}, now=NOW
    )
    assert a.scenario_counts == b.scenario_counts
    assert a.escalated_count == b.escalated_count


def test_station_iterable_input(communes, calm_stations):
    result = simulate_basin_scenario(
        communes, list(calm_stations.values()), {}, now=NOW
    )
    assert result.communes_evaluated > 1500


def test_province_rain_creates_synthetic_weather(communes, calm_stations):
    result = simulate_basin_scenario(
        communes, calm_stations, {}, province_rain_deltas_mm={"kandal": 100}, now=NOW
    )
    assert result.applied_province_rain_deltas_mm == {"Kandal": 100.0}
    assert "[Rain +100mm Kandal]" in result.provenance_tags
    assert result.escalated_count > 0
    assert all(d.province == "Kandal" for d in result.top_escalations)
    assert all("[Rain +100mm Kandal]" in d.provenance for d in result.top_escalations)
    kandal = [r for r in result.scenario_risks if r.province == "Kandal"]
    assert all(r.tier.at_least(RiskTier.ADVISORY) for r in kandal)


def test_province_rain_adds_to_existing_weather(communes, calm_stations):
    code = next(c.province_code for c in communes if c.province_en == "Prey Veng")
    weather = {
        code: WeatherSnapshot(
            province_code=code,
            latitude=11.5,
            longitude=105.3,
            precipitation_48h_mm=30.0,
            precipitation_7d_mm=60.0,
            max_rain_24h_mm=20.0,
            soil_moisture_pct=30.0,
            fetched_at=NOW,
        )
    }
    base = simulate_basin_scenario(communes, calm_stations, weather, now=NOW)
    plus = simulate_basin_scenario(
        communes,
        calm_stations,
        weather,
        province_rain_deltas_mm={"PREY VENG": 15},
        now=NOW,
    )
    assert base.escalated_count == 0
    # 30 + 15 = 45mm 48h crosses the 40mm advisory rule.
    assert plus.escalated_count > 0
    assert weather[code].precipitation_48h_mm == 30.0  # inputs not mutated


def test_unknown_keys_raise(communes, calm_stations):
    with pytest.raises(ValueError):
        simulate_basin_scenario(
            communes, calm_stations, {}, station_deltas_m={"Atlantis": 1.0}
        )
    with pytest.raises(ValueError):
        simulate_basin_scenario(
            communes, calm_stations, {}, province_rain_deltas_mm={"Narnia": 10}
        )


def test_inputs_not_mutated(communes, calm_stations):
    before = calm_stations["014501"].level_m
    simulate_basin_scenario(
        communes, calm_stations, {}, station_deltas_m={"014501": 4.0}, now=NOW
    )
    assert calm_stations["014501"].level_m == before


def test_combined_scenario_performance(communes, calm_stations):
    simulate_basin_scenario(communes, calm_stations, {}, now=NOW)  # warm caches
    started = time.perf_counter()
    result = simulate_basin_scenario(
        communes,
        calm_stations,
        {},
        station_deltas_m={"Kratie": 3.5, "neak luong": 3.2},
        province_rain_deltas_mm={"Kandal": 80, "Prey Veng": 60},
        now=NOW,
    )
    wall_ms = (time.perf_counter() - started) * 1000
    assert result.execution_ms < 500
    assert wall_ms < 500
    assert result.description.startswith("Kratie +3.50m")
    assert len(result.provenance_tags) == 5


async def test_zero_delta_baseline_matches_sync_with_calibrations(repo, make_pipeline):
    """F3: a no-op what-if must reproduce the calibrated tiers sync() persisted."""
    from mekong_shared.models import CommuneCalibration

    pipeline = make_pipeline(repo)
    await pipeline.sync()
    for commune in pipeline.gazetteer.all_communes():
        await repo.save_commune_calibration(
            CommuneCalibration(
                commune_code=commune.code,
                levee_margin_m=50.0,
                lead_time_multiplier=2.0,
                updated_at=NOW,
            )
        )
    await pipeline.sync()  # persists calibrated tiers
    stored = {r.commune_code: r for r in await repo.risk_map()}

    communes_, snapshots, weather, forecasts, calibrations = (
        await pipeline.basin_inputs_with_calibrations()
    )
    assert len(calibrations) == len(communes_)
    result = simulate_basin_scenario(
        communes_,
        snapshots,
        weather,
        flood_forecasts_by_station=forecasts,
        calibrations_by_commune=calibrations,
        now=NOW,
    )

    stored_counts = {t.value: 0 for t in RiskTier}
    for risk in stored.values():
        stored_counts[risk.tier.value] += 1
    assert result.baseline_counts == stored_counts
    assert result.scenario_counts == stored_counts
    assert result.escalated_count == 0
    assert {r.commune_code: r.tier for r in result.scenario_risks} == {
        code: r.tier for code, r in stored.items()
    }
    assert {r.commune_code: r.lead_time_hours for r in result.scenario_risks} == {
        code: r.lead_time_hours for code, r in stored.items()
    }

    # The calibrations are non-trivial: without them the baseline drifts from sync().
    uncalibrated = simulate_basin_scenario(
        communes_, snapshots, weather, flood_forecasts_by_station=forecasts, now=NOW
    )
    assert uncalibrated.baseline_counts != stored_counts


@pytest.mark.asyncio
async def test_basin_inputs_derives_offline_station_from_fallback():
    """Stations without a direct observation still appear in basin_inputs via fallback."""
    from datetime import UTC, datetime
    from pathlib import Path
    from mekong_shared.config import Settings
    from mekong_shared.memory_repo import MemoryRepository
    from mekong_shared.pipeline import Pipeline

    data_dir = Path(__file__).resolve().parents[2] / "data"
    repo = MemoryRepository()
    # Save Prek Kdam (020102) but NOT Kampong Luong (020106, whose fallback_id is 020102).
    await repo.save_observation(
        StationSnapshot(
            station_id="020102",
            name="Prek Kdam",
            river="Tonle Sap",
            level_m=3.45,
            rate_of_rise_m_per_hr=0.0,
            alarm_stage_m=9.5,
            flood_stage_m=10.0,
            recorded_at=datetime(2026, 12, 2, tzinfo=UTC),
        )
    )
    await repo.save_failover_offset("020106", "020102", 0.25)
    pipeline = Pipeline(Settings(data_dir=data_dir, gemini_api_key=""), repo)

    _, snapshots, _, _ = await pipeline.basin_inputs()
    assert "020102" in snapshots
    assert "020106" in snapshots
    assert snapshots["020106"].level_m == pytest.approx(3.70, abs=1e-3)
    assert snapshots["020106"].is_stale_fallback is True


# ---- N1/N5: compact map rows + shared delta bounds -------------------------


def test_scenario_risks_are_compact_map_rows(communes, calm_stations):
    from mekong_shared.scenario import ScenarioMapRow

    result = simulate_basin_scenario(
        communes,
        calm_stations,
        {},
        station_deltas_m={"Kratie": 3.5, "Chaktomuk": 2.0},
        province_rain_deltas_mm={"Kandal": 150},
        now=NOW,
    )
    assert result.communes_evaluated == len(communes) == 1661
    assert len(result.scenario_risks) == 1661
    assert all(isinstance(r, ScenarioMapRow) for r in result.scenario_risks)
    row = result.model_dump(mode="json")["scenario_risks"][0]
    assert set(row) == set(ScenarioMapRow.model_fields)
    for heavy in ("daily_outlook", "drivers", "forecast_sources", "updated_at", "reason"):
        assert heavy not in row
    # Counts / escalations still come from full CommuneRisk rows.
    assert result.escalated_count > 0 and result.top_escalations[0].drivers
    payload = result.model_dump_json().encode("utf-8")
    assert len(payload) < 600_000, len(payload)  # well under the 5 MB sessionStorage quota


@pytest.mark.parametrize(
    ("stations_delta", "rain_delta"),
    [
        ({"Kratie": 20.0}, None),
        ({"Kratie": -6.0}, None),
        ({"Kratie": float("nan")}, None),
        ({"Kratie": float("inf")}, None),
        (None, {"Kandal": -50.0}),
        (None, {"Kandal": 501.0}),
        (None, {"Kandal": float("nan")}),
        ({f"s{i}": 0.1 for i in range(16)}, None),
        (None, {f"p{i}": 1.0 for i in range(26)}),
    ],
)
def test_simulate_rejects_out_of_range_deltas(communes, calm_stations, stations_delta, rain_delta):
    with pytest.raises(ValueError):
        simulate_basin_scenario(
            communes,
            calm_stations,
            {},
            station_deltas_m=stations_delta,
            province_rain_deltas_mm=rain_delta,
        )


def test_validate_scenario_deltas_accepts_bounds():
    from mekong_shared.scenario import (
        RAIN_DELTA_BOUNDS_MM,
        STATION_DELTA_BOUNDS_M,
        validate_scenario_deltas,
    )

    validate_scenario_deltas(None, None)
    validate_scenario_deltas(
        {"a": STATION_DELTA_BOUNDS_M[0], "b": STATION_DELTA_BOUNDS_M[1]},
        {"x": RAIN_DELTA_BOUNDS_MM[0], "y": RAIN_DELTA_BOUNDS_MM[1]},
    )


async def test_advisor_tool_rejects_out_of_range_deltas(repo, make_pipeline):
    from mekong_shared.adk_tools import AdvisorToolContext, AdvisorTools

    tools = AdvisorTools(AdvisorToolContext(make_pipeline(repo), authorized=False))
    for kwargs in (
        {"station_deltas_m": {"Kratie": 20.0}},
        {"station_deltas_m": {"Kratie": float("nan")}},
        {"province_rain_deltas_mm": {"Kandal": -50.0}},
        {"province_rain_deltas_mm": [{"name": "Kandal", "delta": 900}]},
    ):
        result = await tools.simulate_basin_scenario(**kwargs)
        assert "error" in result, kwargs
        assert tools.last_scenario is None


# ---- N6: basin_inputs aligns with the stored risk map -----------------------


async def test_basin_inputs_aligns_with_populated_risk_map(repo, make_pipeline):
    pipeline = make_pipeline(repo)
    gaz = pipeline.gazetteer.all_communes()
    missing = {c.code for c in gaz[:13]}
    await repo.save_commune_risks(
        [_risk(c.code, RiskTier.NORMAL, 10, None) for c in gaz if c.code not in missing]
    )
    communes_, *_ = await pipeline.basin_inputs()
    assert len(communes_) == len(gaz) - 13 == len(await repo.risk_map())
    assert not missing & {c.code for c in communes_}


async def test_basin_inputs_keeps_gazetteer_when_risk_map_is_sparse(repo, make_pipeline):
    pipeline = make_pipeline(repo)
    gaz = pipeline.gazetteer.all_communes()
    communes_, *_ = await pipeline.basin_inputs()
    assert len(communes_) == len(gaz)
    await repo.save_commune_risks([_risk(c.code, RiskTier.NORMAL, 10, None) for c in gaz[:2]])
    communes_, *_ = await pipeline.basin_inputs()
    assert len(communes_) == len(gaz)
