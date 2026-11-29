"""Tests for 11-station MRC roster, GloFAS baselines, gazetteer assignment, and Firestore indexes."""

from __future__ import annotations

import json
from pathlib import Path

from mekong_shared.config import DATA_DIR_DEFAULT, PROJECTS_ROOT
from mekong_shared.spatial import _haversine_km
from mekong_shared.stations import load_stations


def test_stations_roster_has_eleven_live_cambodian_gauges():
    load_stations.cache_clear()
    stations = load_stations(str(DATA_DIR_DEFAULT))
    expected_ids = {
        "014501",  # Stung Treng
        "014901",  # Kratie
        "019802",  # Kompong Cham
        "019806",  # Neak Luong
        "020102",  # Prek Kdam
        "020106",  # Kampong Luong
        "033401",  # Chaktomuk
        "033402",  # Koh Khel
        "430102",  # Siempang
        "550106",  # Kamrieng
        "550107",  # Phnom Koy
    }
    assert set(stations.keys()) == expected_ids
    for st in stations.values():
        assert st.alarm_stage_m < st.flood_stage_m
        if st.fallback_id is not None:
            assert st.fallback_id in stations
        assert st.glofas_lat is not None
        assert st.glofas_lng is not None
        assert st.glofas_p50_m3s is not None
        assert st.glofas_p90_m3s is not None
        assert st.glofas_p95_m3s is not None
        assert st.glofas_p99_m3s is not None
        assert 0 < st.glofas_p50_m3s < st.glofas_p90_m3s < st.glofas_p95_m3s < st.glofas_p99_m3s

    assert stations["430102"].fallback_id == "014501"
    assert stations["430102"].alarm_stage_m == 11.5
    assert stations["430102"].flood_stage_m == 12.5
    assert stations["550106"].fallback_id == "550107"
    assert stations["550106"].alarm_stage_m == 5.0
    assert stations["550106"].flood_stage_m == 6.0
    assert stations["550107"].fallback_id == "550106"
    assert stations["550107"].alarm_stage_m == 5.0
    assert stations["550107"].flood_stage_m == 6.0


def test_koh_khel_glofas_cell_snapped_to_bassac_mainstem():
    """FR-01: Koh Khel (033402) GloFAS cell tracks the Chaktomuk/Mekong mainstem wave (<=20 km, p50>=500)."""
    load_stations.cache_clear()
    st = load_stations(str(DATA_DIR_DEFAULT))["033402"]
    assert st.glofas_lat is not None and st.glofas_lng is not None
    dist_km = _haversine_km(11.242, 105.036, st.glofas_lat, st.glofas_lng)
    assert dist_km <= 20.0, f"Koh Khel GloFAS cell is {dist_km:.2f} km away (>20 km)"
    assert st.glofas_p50_m3s is not None and st.glofas_p50_m3s >= 500.0


def test_gazetteer_communes_assigned_across_expanded_stations():
    load_stations.cache_clear()
    stations = load_stations(str(DATA_DIR_DEFAULT))
    gaz = json.loads((DATA_DIR_DEFAULT / "commune_gazetteer_2025.json").read_text(encoding="utf-8"))
    communes = gaz["communes"]
    assert len(communes) == 1661

    assigned_ids = {c["nearest_station_id"] for c in communes if c["nearest_station_id"]}
    assert assigned_ids.issubset(set(stations.keys()))
    # Verify upstream/Tonle Sap/Prey Veng stations actually pick up communes
    assert {"014501", "014901", "019806", "020106"}.issubset(assigned_ids)
    # Elevations must still be preserved
    with_elev = sum(1 for c in communes if c.get("ground_elevation_m") is not None)
    assert with_elev > 1500


def test_firestore_indexes_file_covers_all_composite_queries():
    indexes_path = Path(PROJECTS_ROOT) / "firestore.indexes.json"
    payload = json.loads(indexes_path.read_text(encoding="utf-8"))
    by_col = {
        idx["collectionGroup"]: [(f["fieldPath"], f["order"]) for f in idx["fields"]]
        for idx in payload["indexes"]
    }
    assert by_col["sentinel_alerts"] == [
        ("commune_id", "ASCENDING"),
        ("dispatched_at", "DESCENDING"),
    ]
    assert by_col["conversation_turns"] == [
        ("chat_id", "ASCENDING"),
        ("created_at", "DESCENDING"),
    ]
    assert by_col["field_reports"] == [
        ("commune_code", "ASCENDING"),
        ("reported_at", "DESCENDING"),
    ]
    assert by_col["agent_runs"] == [
        ("status", "ASCENDING"),
        ("created_at", "DESCENDING"),
    ]
