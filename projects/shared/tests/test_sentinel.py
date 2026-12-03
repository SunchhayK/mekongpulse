"""AC-03 / FR-07: MekongSentinel patrol — escalation alerts and 6h debounce.

Drives the real Pipeline (mock MRC + weather transports, memory repo) and the
real SentinelPatrol through an escalation script using the Kampong Cham corridor
(commune 030502, served by station 019802, which has no gauge datum so the
elevation rule is inert and tiers are fully deterministic).
"""

from __future__ import annotations

import asyncio

from mekong_shared.models import CropStage, CropType, RiskTier
from mekong_shared.sentinel import SentinelPatrol
from mekong_shared.stations import load_stations

from support import healthy_handlers, weather_payload

COMMUNE = "030502"  # Kampong Cham town commune
STATION = "019802"
ALARM, FLOOD = 15.2, 16.2


class RecordingDispatcher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, RiskTier, int, bool, bool]] = []

    async def __call__(self, alert, subscribers, post_to_channel=True) -> int:
        self.calls.append(
            (
                alert.commune_id,
                alert.risk_tier,
                len(subscribers),
                alert.audio_url is not None,
                post_to_channel,
            )
        )
        return len(subscribers)


async def _patrol(repo, settings, make_pipeline, handlers, dispatcher):
    pipeline = make_pipeline(repo, handlers, weather=weather_payload(0.0))
    patrol = SentinelPatrol(pipeline, settings=settings, dispatcher=dispatcher)
    return await patrol.run()


async def test_ac03_escalation_dispatches_with_debounce(
    repo, settings, make_pipeline, gazetteer
):
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("12345", COMMUNE, "RIPENING")
    dispatcher = RecordingDispatcher()
    commune = gazetteer.get(COMMUNE)
    assert commune is not None and commune.nearest_station_id == STATION

    # Run 1 — calm baseline (12.5m, 2.7m below alarm) => NORMAL for this corridor.
    summary1 = await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), dispatcher
    )
    assert [a for a in summary1.alerts if a.commune_id == COMMUNE] == []
    assert repo.risks[COMMUNE].tier is RiskTier.NORMAL

    # Run 2 — stage jumps above alarm with a slow rise => NORMAL -> WARNING escalation.
    summary2 = await _patrol(
        repo,
        settings,
        make_pipeline,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        dispatcher,
    )
    escalated = [a for a in summary2.alerts if a.commune_id == COMMUNE]
    # Public stage-unknown post first, then the ripening subscriber's own alert.
    assert len(escalated) == 2, [a.commune_id for a in summary2.alerts]
    public, alert = escalated
    assert public.crop_stage is None and public.recipients_count == 0
    assert alert.risk_tier is RiskTier.WARNING
    assert alert.recipients_count == 1  # one subscriber
    assert alert.lead_time_hours == 35  # (16.2 - 15.5) / 0.02 m/hr
    # audit trail (AC-03: log the dispatch run and recipient count)
    assert any(a.commune_id == COMMUNE for a in repo.sentinel_alerts)
    assert any(d["commune_id"] == COMMUNE for d in repo.dispatches)
    assert repo.subscriptions[("12345", COMMUNE)].last_notified_risk_tier is RiskTier.WARNING

    # Run 3 — stage floods (16.5m) => WARNING -> DANGER MUST bypass 6h debounce (BUG-03).
    summary3 = await _patrol(
        repo,
        settings,
        make_pipeline,
        healthy_handlers(levels={STATION: 16.5}, rates={STATION: 0.02}),
        dispatcher,
    )
    assert COMMUNE not in summary3.debounced
    danger_alerts = [a for a in summary3.alerts if a.commune_id == COMMUNE]
    assert len(danger_alerts) == 2  # public stage-unknown post + ripening subscriber
    assert all(a.risk_tier is RiskTier.DANGER for a in danger_alerts)
    assert len([a for a in repo.sentinel_alerts if a.commune_id == COMMUNE]) == 4  # 2 per escalation

    # Run 4 — drops to NORMAL then bounces back to WARNING within 6h => debounced
    # because WARNING.severity <= last.risk_tier.severity (DANGER).
    await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), dispatcher
    )
    summary5 = await _patrol(
        repo,
        settings,
        make_pipeline,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        dispatcher,
    )
    assert COMMUNE in summary5.debounced
    assert [a for a in summary5.alerts if a.commune_id == COMMUNE] == []

    # Patrol run audit rows
    assert len(repo.patrol_runs) == 5
    assert repo.patrol_runs[-1].communes_evaluated > 500


async def test_escalation_personalizes_by_stored_stage(repo, settings, make_pipeline):
    """FR-09: push alerts use each subscriber's stored stage; one channel post total."""
    settings = settings.model_copy(update={"sentinel_auto_channel_broadcast": True})
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("12345", COMMUNE, "RIPENING")
    await repo.upsert_subscription("67890", COMMUNE, "VEGETATIVE")
    dispatcher = RecordingDispatcher()

    await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), dispatcher
    )
    summary = await _patrol(
        repo,
        settings,
        make_pipeline,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        dispatcher,
    )

    escalated = [a for a in summary.alerts if a.commune_id == COMMUNE]
    # The stage-unknown public post goes first; each stage group then gets its
    # own directive set and no second channel post.
    assert [a.directive_title for a in escalated] == [
        "Prepare sluice gates and field drainage",
        "Emergency harvest acceleration",
        "Prepare sluice gates and field drainage",
    ]
    assert [a.recipients_count for a in escalated] == [0, 1, 1]
    commune_calls = [c for c in dispatcher.calls if c[0] == COMMUNE]
    assert [(c[2], c[4]) for c in commune_calls] == [(0, True), (1, False), (1, False)]
    for chat_id in ("12345", "67890"):
        assert repo.subscriptions[(chat_id, COMMUNE)].last_notified_risk_tier is RiskTier.WARNING
    assert len([d for d in repo.dispatches if d["commune_id"] == COMMUNE]) == 3  # public + 2 stages


async def test_sentinel_never_auto_posts_public_channel_by_default(
    repo, settings, make_pipeline
):
    """T0: public channel posts are officer-gated; the patrol only DMs subscribers."""
    assert settings.sentinel_auto_channel_broadcast is False
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("12345", COMMUNE, "RIPENING")
    dispatcher = RecordingDispatcher()

    await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), dispatcher
    )
    summary = await _patrol(
        repo,
        settings,
        make_pipeline,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        dispatcher,
    )

    assert [a for a in summary.alerts if a.commune_id == COMMUNE]
    assert dispatcher.calls
    assert all(call[4] is False for call in dispatcher.calls)
    assert repo.subscriptions[("12345", COMMUNE)].last_notified_risk_tier is RiskTier.WARNING


async def test_patrol_without_subscribers_records_zero_recipients(
    repo, settings, make_pipeline, gazetteer
):
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    dispatcher = RecordingDispatcher()
    await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), dispatcher
    )
    summary = await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 15.5}), dispatcher
    )
    alerts = [a for a in summary.alerts if a.commune_id == COMMUNE]
    assert len(alerts) == 1 and alerts[0].recipients_count == 0


async def test_patrol_alert_carries_text_when_tts_unavailable(
    repo, settings, make_pipeline
):
    """JRN-05 fallback: no Gemini key in dev => text bulletin, audio None."""
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    dispatcher = RecordingDispatcher()
    await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), dispatcher
    )
    summary = await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 15.5}), dispatcher
    )
    alert = next(a for a in summary.alerts if a.commune_id == COMMUNE)
    assert alert.audio_url is None
    assert "ប្រកាសព្រមាន" in alert.bulletin_text or "ប្រកាសអាសន្ន" in alert.bulletin_text
    assert alert.english_bulletin
    assert alert.directive_title


async def test_patrol_presynthesizes_audio_for_warning_communes(
    repo, settings, make_pipeline, tmp_path
):
    """IMP-06: communes entering WARNING/DANGER pre-warm Khmer MP3 audio without breaking patrol."""
    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.tts import AudioArtifact

    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    dispatcher = RecordingDispatcher()

    gemini_settings = settings.model_copy(update={"gemini_api_key": "test-key"})
    synth_calls = {"count": 0}

    class StubTTS:
        async def synthesize(self, text: str) -> AudioArtifact:
            synth_calls["count"] += 1
            return AudioArtifact(
                data=b"\xff\xfb\x90\x00fake-mp3", mime_type="audio/mpeg", duration_seconds=12.0
            )

    audio_store = LocalAudioStore(tmp_path / "audio", "http://localhost:8080")

    p1 = make_pipeline(repo, healthy_handlers(levels={STATION: 12.5}), weather=weather_payload(0.0))
    await SentinelPatrol(p1, settings=gemini_settings, dispatcher=dispatcher).run()

    p2 = make_pipeline(repo, healthy_handlers(levels={STATION: 15.5}), weather=weather_payload(0.0))
    p2.settings = gemini_settings
    p2.tts = StubTTS()  # type: ignore[assignment]
    p2.audio_store = audio_store
    summary = await SentinelPatrol(p2, settings=gemini_settings, dispatcher=dispatcher).run()

    from mekong_shared.sentinel import MAX_PREWARM_COMMUNES

    assert any(a.commune_id == COMMUNE for a in summary.alerts)
    assert synth_calls["count"] == MAX_PREWARM_COMMUNES
    assert len(list((tmp_path / "audio").rglob("*.mp3"))) == MAX_PREWARM_COMMUNES


async def test_escalation_propagates_crop_type_vegetables_and_livestock(
    repo, settings, make_pipeline
):
    """FR-02: SentinelPatrol groups by (crop_type, crop_stage) and forwards crop_type."""
    settings = settings.model_copy(update={"sentinel_auto_channel_broadcast": True})
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("1001", COMMUNE, "RIPENING", crop_type="RICE")
    await repo.upsert_subscription("1002", COMMUNE, None, crop_type="VEGETABLES")
    await repo.upsert_subscription("1003", COMMUNE, None, crop_type="LIVESTOCK")
    dispatcher = RecordingDispatcher()

    await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), dispatcher
    )
    summary = await _patrol(
        repo,
        settings,
        make_pipeline,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        dispatcher,
    )

    escalated = [a for a in summary.alerts if a.commune_id == COMMUNE]
    assert [a.directive_title for a in escalated] == [
        "Prepare sluice gates and field drainage",
        "Emergency harvest acceleration",
        "Harvest market-ready vegetables early",
        "Prepare livestock relocation and stockpile fodder",
    ]
    assert [a.recipients_count for a in escalated] == [0, 1, 1, 1]
    commune_calls = [c for c in dispatcher.calls if c[0] == COMMUNE]
    assert [(c[2], c[4]) for c in commune_calls] == [(0, True), (1, False), (1, False), (1, False)]
    for chat_id in ("1001", "1002", "1003"):
        assert repo.subscriptions[(chat_id, COMMUNE)].last_notified_risk_tier is RiskTier.WARNING


async def test_patrol_assigns_real_run_id_before_dispatch_and_groups_by_crop_profile(
    repo, settings, make_pipeline
):
    """FR-06: patrol_run_id is populated before dispatch and alerts carry (crop_type, crop_stage)."""
    settings = settings.model_copy(update={"sentinel_auto_channel_broadcast": True})
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("111", COMMUNE, "RIPENING", crop_type="RICE")
    await repo.upsert_subscription("222", COMMUNE, "TILLERING", crop_type="RICE")
    await repo.upsert_subscription("333", COMMUNE, None, crop_type="VEGETABLES")

    seen_during_dispatch = []

    async def capturing_dispatcher(alert, subscribers, post_to_channel=True) -> int:
        if alert.commune_id == COMMUNE:
            seen_during_dispatch.append(
                (alert.patrol_run_id, alert.crop_type, alert.crop_stage, len(subscribers), post_to_channel)
            )
        return len(subscribers)

    await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), capturing_dispatcher
    )
    seen_during_dispatch.clear()

    summary = await _patrol(
        repo,
        settings,
        make_pipeline,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        capturing_dispatcher,
    )

    assert summary.run is not None
    assert len(seen_during_dispatch) == 4
    for run_id, _, _, _, _ in seen_during_dispatch:
        assert run_id is not None
        assert run_id == summary.run.id

    profiles = [(ct, cs, count, chan) for _, ct, cs, count, chan in seen_during_dispatch]
    assert profiles == [
        (CropType.RICE, None, 0, True),
        (CropType.RICE, CropStage.RIPENING, 1, False),
        (CropType.RICE, CropStage.TILLERING, 1, False),
        (CropType.VEGETABLES, None, 1, False),
    ]
    escalated = [a for a in summary.alerts if a.commune_id == COMMUNE]
    assert [a.directive_title for a in escalated] == [
        "Prepare sluice gates and field drainage",
        "Emergency harvest acceleration",
        "Prepare sluice gates and field drainage",
        "Harvest market-ready vegetables early",
    ]


async def test_patrol_touches_notified_only_for_delivered_subscribers(
    repo, settings, make_pipeline
):
    """FR-06: touch_notified is called only for chats that actually succeeded."""
    from mekong_shared.sentinel import DispatchResult

    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("111", COMMUNE, "RIPENING")
    await repo.upsert_subscription("222", COMMUNE, "RIPENING")

    async def partial_dispatcher(alert, subscribers, post_to_channel=True):
        if alert.commune_id != COMMUNE:
            return DispatchResult([])
        # Only chat 111 succeeded; chat 222 failed.
        return DispatchResult(["111"], failed_chat_ids=["222"])

    await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), partial_dispatcher
    )
    summary = await _patrol(
        repo,
        settings,
        make_pipeline,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        partial_dispatcher,
    )

    escalated = [a for a in summary.alerts if a.commune_id == COMMUNE]
    assert len(escalated) == 2  # public stage-unknown post + ripening group
    assert escalated[1].recipients_count == 1
    assert repo.subscriptions[("111", COMMUNE)].last_notified_risk_tier is RiskTier.WARNING
    assert repo.subscriptions[("111", COMMUNE)].last_notified_at is not None
    assert repo.subscriptions[("222", COMMUNE)].last_notified_risk_tier is None
    assert repo.subscriptions[("222", COMMUNE)].last_notified_at is None


async def test_patrol_single_flight_lock_prevents_concurrent_double_dispatch(
    repo, settings, make_pipeline
):
    """FR-06: overlapping SentinelPatrol.run() calls cannot double-dispatch; lock releases in finally."""
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("111", COMMUNE, "RIPENING")
    dispatcher = RecordingDispatcher()

    await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), dispatcher
    )

    rising = make_pipeline(
        repo, healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}), weather=weather_payload(0.0)
    )
    entered_sync = asyncio.Event()
    release_sync = asyncio.Event()
    orig_sync = rising.sync
    sync_calls = 0

    async def gated_sync():
        nonlocal sync_calls
        sync_calls += 1
        if sync_calls == 1:
            entered_sync.set()
            await release_sync.wait()
        return await orig_sync()

    rising.sync = gated_sync  # type: ignore[method-assign]
    patrol = SentinelPatrol(rising, settings=settings, dispatcher=dispatcher)

    task1 = asyncio.create_task(patrol.run())
    await entered_sync.wait()

    # Second overlapping call must be skipped immediately while first holds lock.
    summary2 = await patrol.run()
    assert summary2.skipped is True
    assert summary2.run is None
    assert summary2.alerts == []

    release_sync.set()
    summary1 = await task1
    assert summary1.skipped is False
    assert summary1.run is not None
    # One dispatch pass: public stage-unknown post + ripening group.
    assert len([a for a in summary1.alerts if a.commune_id == COMMUNE]) == 2
    assert len([c for c in dispatcher.calls if c[0] == COMMUNE]) == 2
    assert len(repo.patrol_runs) == 2  # baseline + single escalation run

    # Lock is also released when sync fails so future runs recover cleanly.
    async def failing_sync():
        raise RuntimeError("transient mrc outage")

    rising.sync = failing_sync  # type: ignore[method-assign]
    try:
        await patrol.run()
        raise AssertionError("expected RuntimeError")
    except RuntimeError:
        pass

    rising.sync = orig_sync  # type: ignore[method-assign]
    recovered = await patrol.run()
    assert recovered.skipped is False
    assert recovered.run is not None


async def test_prewarm_targets_stage_unknown_view(repo, settings, make_pipeline):
    """The commune page's default (no stage) view is the one pre-warmed, not RIPENING."""
    pipeline = make_pipeline(repo, healthy_handlers(levels={STATION: 12.5}), weather=weather_payload(0.0))
    stages: list[CropStage | None] = []

    async def record(code, stage, **kwargs):
        stages.append(stage)

    pipeline.assess_commune = record  # type: ignore[method-assign]
    await SentinelPatrol(pipeline, settings=settings)._presynthesize_commune_audio(COMMUNE)
    assert stages == [None]


class AlertRecorder:
    def __init__(self) -> None:
        self.sent: list[tuple[object, list[str], bool]] = []

    async def __call__(self, alert, subscribers, post_to_channel=True) -> int:
        self.sent.append((alert, [s.telegram_chat_id for s in subscribers], post_to_channel))
        return len(subscribers)

    def for_commune(self) -> list[tuple[object, list[str], bool]]:
        return [entry for entry in self.sent if entry[0].commune_id == COMMUNE]


CALM = {STATION: 12.5}
RISING = ({STATION: 15.5}, {STATION: 0.02})


async def _warn(repo, settings, make_pipeline, dispatcher) -> None:
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("111", COMMUNE, "RIPENING")
    await repo.upsert_subscription("222", COMMUNE, "RIPENING")
    await _patrol(repo, settings, make_pipeline, healthy_handlers(levels=CALM), dispatcher)
    levels, rates = RISING
    await _patrol(  # NORMAL -> WARNING
        repo, settings, make_pipeline, healthy_handlers(levels=levels, rates=rates), dispatcher
    )
    dispatcher.sent.clear()


async def test_all_clear_goes_once_to_warned_subscribers_after_debounce(
    repo, settings, make_pipeline
):
    """WARNING -> NORMAL tells the farmers we warned; never a channel post, never twice."""
    settings = settings.model_copy(update={"sentinel_debounce_hours": 0})
    dispatcher = AlertRecorder()
    await _warn(repo, settings, make_pipeline, dispatcher)
    await repo.upsert_subscription("333", COMMUNE, "RIPENING")  # joined after the warning

    summary = await _patrol(
        repo, settings, make_pipeline, healthy_handlers(levels=CALM), dispatcher
    )

    [(clear, chat_ids, post_to_channel)] = dispatcher.for_commune()
    assert clear.risk_tier is RiskTier.NORMAL
    assert clear.audio_url is None
    text = clear.bulletin_text
    assert text.startswith("✅")
    assert "ធម្មតា" in text and "All clear" in text
    assert text.index("ធម្មតា") < text.index("All clear")  # Khmer first
    assert sorted(chat_ids) == ["111", "222"]  # "333" was never warned
    assert post_to_channel is False
    assert repo.subscriptions[("111", COMMUNE)].last_notified_risk_tier is RiskTier.NORMAL
    assert [a for a in summary.alerts if a.commune_id == COMMUNE] == []  # not an escalation

    dispatcher.sent.clear()
    await _patrol(repo, settings, make_pipeline, healthy_handlers(levels=CALM), dispatcher)
    assert dispatcher.for_commune() == []


async def test_all_clear_waits_out_the_debounce_window(repo, settings, make_pipeline):
    """Inside the 6h window a re-rise would be debounced, so never announce all clear."""
    dispatcher = AlertRecorder()
    await _warn(repo, settings, make_pipeline, dispatcher)

    await _patrol(repo, settings, make_pipeline, healthy_handlers(levels=CALM), dispatcher)

    assert dispatcher.for_commune() == []
    assert repo.subscriptions[("111", COMMUNE)].last_notified_risk_tier is RiskTier.WARNING


async def test_public_post_never_tells_everyone_to_emergency_harvest(repo, settings, make_pipeline):
    """The channel reaches farmers at every stage: it gets stage-unknown advice.

    Rice subscribers with no stage (legacy rows) share that post's profile
    instead of a silent RIPENING default.
    """
    settings = settings.model_copy(update={"sentinel_auto_channel_broadcast": True})
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("111", COMMUNE, None, crop_type="RICE")
    calls: list[tuple[object, list[str], bool]] = []

    async def dispatcher(alert, subscribers, post_to_channel=True) -> int:
        if alert.commune_id == COMMUNE:
            calls.append((alert, [s.telegram_chat_id for s in subscribers], post_to_channel))
        return len(subscribers)

    await _patrol(repo, settings, make_pipeline, healthy_handlers(levels={STATION: 12.5}), dispatcher)
    calls.clear()
    await _patrol(
        repo,
        settings,
        make_pipeline,
        healthy_handlers(levels={STATION: 15.5}, rates={STATION: 0.02}),
        dispatcher,
    )

    [(alert, chat_ids, post_to_channel)] = calls
    assert post_to_channel is True
    assert alert.crop_stage is None
    assert chat_ids == ["111"]
    assert "harvest" not in alert.directive_title.lower()
    assert "Emergency harvest" not in alert.english_bulletin
    assert "Protect seed and inputs" in alert.english_bulletin
