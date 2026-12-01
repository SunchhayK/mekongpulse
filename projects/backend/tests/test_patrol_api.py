"""Sentinel patrol endpoint: baseline runs and escalation detection."""

from __future__ import annotations

from mekong_shared.stations import load_stations

from support import healthy_handlers, running_client, weather_payload

COMMUNE = "030502"
STATION = "019802"


async def test_patrol_run_baseline(client, repo):
    response = await client.post("/api/v1/patrol/run")
    assert response.status_code == 200
    body = response.json()
    assert body["run"]["stations_polled"] == 11
    assert body["run"]["communes_evaluated"] == 1661
    assert body["run"]["alerts_dispatched_count"] == len(body["alerts"])
    assert body["run"]["id"] == 1
    assert len(repo.patrol_runs) == 1
    # calm stage: this corridor must not alert
    assert [a for a in body["alerts"] if a["commune_id"] == COMMUNE] == []


async def test_patrol_detects_escalation_across_ticks(repo, settings, make_pipeline, make_app):
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("12345", COMMUNE, "RIPENING")

    calm = make_pipeline(repo, healthy_handlers(levels={STATION: 12.5}), weather_payload(0.0))
    app_calm = make_app(repository=repo, pipeline=calm)
    async with running_client(app_calm) as client:
        first = (await client.post("/api/v1/patrol/run")).json()
        assert [a for a in first["alerts"] if a["commune_id"] == COMMUNE] == []

    rising = make_pipeline(
        repo,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        weather_payload(0.0),
    )
    app_rising = make_app(repository=repo, pipeline=rising)
    async with running_client(app_rising) as client:
        second = (await client.post("/api/v1/patrol/run")).json()
        escalated = [a for a in second["alerts"] if a["commune_id"] == COMMUNE]
        assert len(escalated) == 2  # public stage-unknown post + ripening subscriber
        public, alert = escalated
        assert public["crop_stage"] is None
        assert alert["risk_tier"] == "WARNING"
        assert "ប្រមូលផល" in alert["bulletin_text"]  # harvest directive for ripening rice
        assert second["run"]["alerts_dispatched_count"] == len(second["alerts"])

    assert len(repo.patrol_runs) == 2
    assert repo.patrol_runs[-1].alerts_dispatched_count >= 1


async def test_patrol_run_concurrent_overlap_is_single_flight(
    repo, settings, make_pipeline, make_app
):
    """FR-06: overlapping POST /api/v1/patrol/run calls skip cleanly without double-dispatch."""
    import asyncio

    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("12345", COMMUNE, "RIPENING")

    calm = make_pipeline(repo, healthy_handlers(levels={STATION: 12.5}), weather_payload(0.0))
    app_calm = make_app(repository=repo, pipeline=calm)
    async with running_client(app_calm) as client:
        resp = await client.post("/api/v1/patrol/run")
        assert resp.status_code == 200

    rising = make_pipeline(
        repo,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        weather_payload(0.0),
    )
    entered = asyncio.Event()
    release = asyncio.Event()
    orig_sync = rising.sync
    sync_calls = 0

    async def gated_sync():
        nonlocal sync_calls
        sync_calls += 1
        if sync_calls == 1:
            entered.set()
            await release.wait()
        return await orig_sync()

    rising.sync = gated_sync  # type: ignore[method-assign]
    app_rising = make_app(repository=repo, pipeline=rising)
    async with running_client(app_rising) as client:
        req1 = asyncio.create_task(client.post("/api/v1/patrol/run"))
        await entered.wait()

        resp2 = await client.post("/api/v1/patrol/run")
        assert resp2.status_code == 200
        body2 = resp2.json()
        assert body2["skipped"] is True
        assert body2["status"] == "skipped"
        assert body2["run"] is None
        assert body2["alerts"] == []
        assert body2["watch_runs_queued"] == 0

        release.set()
        resp1 = await req1
        assert resp1.status_code == 200
        body1 = resp1.json()
        assert body1["skipped"] is False
        assert any(a["commune_id"] == COMMUNE for a in body1["alerts"])

        # After lock release, a subsequent call runs normally (not skipped).
        rising.sync = orig_sync  # type: ignore[method-assign]
        resp3 = await client.post("/api/v1/patrol/run")
        assert resp3.status_code == 200
        assert resp3.json()["skipped"] is False

    assert len(repo.patrol_runs) == 3  # baseline + single escalation + post-release run
