"""TEST-HYD-02, AC-06, INV-02: station outage failover ladder.

Live -> adjacent station (empirical offset) -> cached reading (stale) -> skip.
None of these may raise; every outcome is logged as a telemetry warning.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from mekong_shared.models import StationSnapshot
from mekong_shared.stations import load_stations

from support import healthy_handlers, mrc_payload


async def test_failover_to_adjacent_station_with_empirical_offset(repo, stations, make_pipeline):
    """TEST-HYD-02 / AC-06: 020102 -> 033401 fallback, explicit staleness."""
    await repo.save_failover_offset("020102", "033401", -0.25)
    handlers = {
        "020102": 500,
        "033401": mrc_payload("033401", level=9.25),
    }
    pipeline = make_pipeline(repo, handlers)
    snapshot, warnings = await pipeline.poll_station(stations["020102"], stations)

    assert snapshot is not None
    assert snapshot.station_id == "020102"
    assert snapshot.is_stale_fallback is True
    assert snapshot.source == "fallback"
    assert snapshot.fallback_offset_m == pytest.approx(-0.25)
    assert snapshot.level_m == pytest.approx(9.0, abs=1e-6)  # 9.25 + (-0.25)
    # stages still come from the roster of the requested station
    assert snapshot.alarm_stage_m == 9.5 and snapshot.flood_stage_m == 10.0
    kinds = [w.kind for w in warnings]
    assert "STATION_UNAVAILABLE" in kinds and "FALLBACK_USED" in kinds
    # AC-06: the warning is persisted (Firestore in prod, repo here)
    assert any(w.station_id == "020102" for w in repo.warnings)


async def test_failover_falls_back_to_cache_when_all_endpoints_down(repo, stations, make_pipeline):
    """INV-02: last resort is the previous reading, with an explicit staleness age."""
    cached = StationSnapshot(
        station_id="020102",
        name="Prek Kdam",
        river="Tonlesap",
        level_m=6.4,
        alarm_stage_m=9.5,
        flood_stage_m=10.0,
        rate_of_rise_m_per_hr=0.01,
        recorded_at=datetime.now(timezone.utc),
    )
    await repo.save_observation(cached)
    pipeline = make_pipeline(repo, {"020102": 500, "033401": 500})
    snapshot, warnings = await pipeline.poll_station(stations["020102"], stations)

    assert snapshot is not None
    assert snapshot.source == "cache"
    assert snapshot.is_stale_fallback is True
    assert snapshot.level_m == 6.4
    assert any(w.kind == "CACHE_USED" for w in warnings)


async def test_all_sources_down_skips_station_without_crashing(repo, stations, make_pipeline):
    """INV-02: a fully dead station must not fail the ingestion run."""
    pipeline = make_pipeline(repo, {"020102": 500, "033401": 500})
    snapshot, warnings = await pipeline.poll_station(stations["020102"], stations)

    assert snapshot is None
    assert [w.kind for w in warnings][-1] == "STATION_DROPPED"
    assert any(w.kind == "STATION_DROPPED" for w in repo.warnings)


async def test_force_fallback_skips_live_call(repo, stations, make_pipeline):
    await repo.save_failover_offset("020102", "033401", -0.5)
    handlers = {
        "020102": mrc_payload("020102", level=6.5),
        "033401": mrc_payload("033401", level=9.0),
    }
    pipeline = make_pipeline(repo, handlers)
    snapshot, _ = await pipeline.poll_station(stations["020102"], stations, force_fallback=True)
    assert snapshot is not None and snapshot.source == "fallback"
    assert snapshot.level_m == pytest.approx(8.5, abs=1e-6)


async def test_sync_runs_with_one_station_down(repo, make_pipeline, settings):
    """A full sync with one dead station still evaluates the other corridors."""
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    handlers: dict[str, dict | int] = {**healthy_handlers(), "019802": 500}
    pipeline = make_pipeline(repo, handlers)
    summary, _ = await pipeline.sync()
    assert summary.stations_polled == len(stations) - 1
    assert "019802" in summary.stations_failed
    assert summary.communes_evaluated > 1000


async def test_qc_spike_triggers_failover_to_adjacent_station(repo, stations, make_pipeline):
    """BUG-10 / IMP-05: a rejected spike falls back to the adjacent station with offset."""
    await repo.save_failover_offset("020102", "033401", -0.25)
    bad = mrc_payload("020102", level=6.5)
    bad["measurements"][-1]["w"] = 7.8  # +1.3m 15-min spike -> QC_SPIKE_REJECTED
    handlers = {
        "020102": bad,
        "033401": mrc_payload("033401", level=9.25),
    }
    pipeline = make_pipeline(repo, handlers)
    snapshot, warnings = await pipeline.poll_station(stations["020102"], stations)

    assert snapshot is not None
    assert snapshot.source == "fallback"
    assert snapshot.level_m == pytest.approx(9.0, abs=1e-6)
    kinds = [w.kind for w in warnings]
    assert "QC_SPIKE_REJECTED" in kinds
    assert "FALLBACK_USED" in kinds


# --- FR-01: Rolling failover offset refresh, 72h cache cap, fallback stages ---


async def test_rolling_offset_refresh_recomputes_offsets_older_than_7_days(
    repo, make_pipeline, settings
):
    """Persisted offsets older than 7 days must recompute from paired recent series."""
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))

    # Seed stale offset (10 days old) for 020102 -> 033401 and fresh offset (2 days old) for 033402 -> 033401
    await repo.save_failover_offset("020102", "033401", 9.99)
    await repo.save_failover_offset("033402", "033401", -2.22)
    now = datetime.now(timezone.utc)
    if not hasattr(repo, "offset_updated_at"):
        repo.offset_updated_at = {}
    repo.offset_updated_at["020102"] = now - timedelta(days=10)
    repo.offset_updated_at["033402"] = now - timedelta(days=2)

    # Healthy levels: 020102=6.5, 033401=7.8 -> true paired diff is -1.3
    handlers = healthy_handlers(levels={"020102": 6.5, "033401": 7.8, "033402": 5.2})
    pipeline = make_pipeline(repo, handlers)
    await pipeline.sync()

    # Stale (>7d) offset recomputed; fresh (2d) offset preserved
    assert await repo.get_failover_offset("020102") == pytest.approx(-1.3, abs=1e-3)
    assert await repo.get_failover_offset("033402") == pytest.approx(-2.22, abs=1e-3)


async def test_cached_station_fallback_rejected_when_older_than_72_hours(
    repo, stations, make_pipeline
):
    """Cached fallback older than 72 hours must be rejected instead of serving stale data."""
    very_old = StationSnapshot(
        station_id="020102",
        name="Prek Kdam",
        river="Tonlesap",
        level_m=6.4,
        alarm_stage_m=9.5,
        flood_stage_m=10.0,
        rate_of_rise_m_per_hr=0.01,
        recorded_at=datetime.now(timezone.utc) - timedelta(hours=73),
    )
    await repo.save_observation(very_old)
    pipeline = make_pipeline(repo, {"020102": 500, "033401": 500})
    snapshot, warnings = await pipeline.poll_station(stations["020102"], stations)

    assert snapshot is None
    kinds = [w.kind for w in warnings]
    assert "CACHE_USED" not in kinds
    assert kinds[-1] == "STATION_DROPPED"


async def test_cached_station_fallback_accepted_within_72_hours_with_real_age(
    repo, stations, make_pipeline
):
    """Cached fallback within 72 hours is accepted and reports accurate staleness_minutes."""
    recent_cache = StationSnapshot(
        station_id="020102",
        name="Prek Kdam",
        river="Tonlesap",
        level_m=6.4,
        alarm_stage_m=9.5,
        flood_stage_m=10.0,
        rate_of_rise_m_per_hr=0.01,
        recorded_at=datetime.now(timezone.utc) - timedelta(hours=24),
    )
    await repo.save_observation(recent_cache)
    pipeline = make_pipeline(repo, {"020102": 500, "033401": 500})
    snapshot, warnings = await pipeline.poll_station(stations["020102"], stations)

    assert snapshot is not None
    assert snapshot.source == "cache"
    assert snapshot.is_stale_fallback is True
    assert snapshot.staleness_minutes is not None
    assert snapshot.staleness_minutes >= 24 * 60 - 1
    assert any(w.kind == "CACHE_USED" for w in warnings)


async def test_on_demand_fetch_station_uses_fallback_stages_when_mrc_omits_them(
    repo, make_pipeline, settings
):
    """On-demand paths (assess_commune, build_evidence, get_station_telemetry) pass roster stages."""
    from mekong_shared.adk_tools import AdvisorToolContext, AdvisorTools
    from mekong_shared.evidence import build_evidence
    from mekong_shared.models import CropStage

    payload = mrc_payload("020106", level=5.5)
    payload["station"]["alarmStage"] = None
    payload["station"]["floodStage"] = None

    # Find a real commune assigned to 020106
    pipeline = make_pipeline(repo, {"020106": payload})
    commune = next(
        c for c in pipeline.gazetteer.all_communes() if c.nearest_station_id == "020106"
    )

    # 1. assess_commune
    res = await pipeline.assess_commune(commune.code, CropStage.RIPENING)
    assert res.commune_code == commune.code

    # 2. build_evidence (clear cached observation so it fetches live on-demand)
    repo.observations.clear()
    ev = await build_evidence(pipeline, commune.code)
    assert ev.station.alarm_stage_m == 8.5
    assert ev.station.flood_stage_m == 9.5

    # 3. AdvisorTools.get_station_telemetry
    repo.observations.clear()
    tools = AdvisorTools(AdvisorToolContext(pipeline))
    tel = await tools.get_station_telemetry("020106")
    assert "error" not in tel
    assert tel["alarm_stage_m"] == 8.5
    assert tel["flood_stage_m"] == 9.5
