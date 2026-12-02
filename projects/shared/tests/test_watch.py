"""Watch-officer runs: deterministic draft, tool trace, pending approval."""

from __future__ import annotations

from mekong_shared.adk_agent import AdvisorUnavailable, ScriptedLLM, StepResult
from mekong_shared.models import AgentRunStatus
from mekong_shared.watch import pick_watch_commune, run_watch

from support import healthy_handlers

COMMUNE = "030502"


async def _synced(repo, make_pipeline):
    pipeline = make_pipeline(repo, healthy_handlers())
    await pipeline.sync()
    return pipeline


async def test_watch_run_creates_pending_approval_with_tool_trace(repo, make_pipeline):
    pipeline = await _synced(repo, make_pipeline)
    scripted = ScriptedLLM(
        [
            StepResult(calls=[("get_commune_evidence", {"commune_id": COMMUNE})]),
            StepResult(text="The station is above the alarm stage; review the flood draft."),
        ]
    )

    run = await run_watch(pipeline, COMMUNE, llm=scripted)

    assert run.status is AgentRunStatus.PENDING_APPROVAL
    assert run.draft_khmer
    assert "review" in run.rationale.lower()
    assert any(call["name"] == "get_commune_evidence" for call in run.tool_calls)
    assert run.published_at is None and run.published_message_id is None

    stored = await repo.get_agent_run(run.id)
    assert stored is not None and stored.id == run.id
    assert (await repo.list_agent_runs())[0].id == run.id


async def test_watch_run_keeps_draft_when_agent_is_unavailable(repo, make_pipeline):
    pipeline = await _synced(repo, make_pipeline)

    class FailingLLM:
        async def step(self, contents):
            raise AdvisorUnavailable("provider unavailable")

    run = await run_watch(pipeline, COMMUNE, llm=FailingLLM())

    assert run.status is AgentRunStatus.PENDING_APPROVAL
    assert "provider unavailable" in (run.error or "")
    assert run.draft_khmer  # deterministic draft remains reviewable
    assert run.tool_calls == []


async def test_pick_watch_commune_returns_a_scored_commune(repo, make_pipeline):
    pipeline = await _synced(repo, make_pipeline)
    code = await pick_watch_commune(pipeline)
    assert code in {risk.commune_code for risk in await repo.risk_map()}


async def test_satellite_mismatch_run_asks_the_agent_to_review_the_radar(repo, make_pipeline):
    pipeline = await _synced(repo, make_pipeline)
    scripted = ScriptedLLM([StepResult(text="Radar shows more water; review the draft.")])

    run = await run_watch(pipeline, COMMUNE, trigger="satellite_mismatch", llm=scripted)

    assert run.trigger == "satellite_mismatch"
    assert run.status is AgentRunStatus.PENDING_APPROVAL
    prompt = scripted.contents_seen[0][-1]["parts"][0]["text"]
    assert "inspect_satellite" in prompt and "more water" in prompt


async def test_watch_run_records_evidence_hash(repo, make_pipeline):
    pipeline = await _synced(repo, make_pipeline)

    class FailingLLM:
        async def step(self, contents):
            raise AdvisorUnavailable("provider unavailable")

    run = await run_watch(pipeline, COMMUNE, llm=FailingLLM())

    assert run.evidence_hash and len(run.evidence_hash) == 64
    assert run.audio_url is None  # no audio store wired: no lookup, no synthesis
    assert run.cap_xml is None and run.audit_hash is None
    stored = await repo.get_agent_run(run.id)
    assert stored.evidence_hash == run.evidence_hash


class _FailingLLM:
    async def step(self, contents):
        raise AdvisorUnavailable("provider unavailable")


def _forbid_bulletin_build(pipeline, monkeypatch):
    async def no_build(*args, **kwargs):
        raise AssertionError("voice prep must never call bulletin.build (Gemini polish)")

    monkeypatch.setattr(pipeline.bulletin, "build", no_build)


async def test_watch_run_synthesizes_voice_note_and_stores_url_and_uri(
    repo, make_pipeline, monkeypatch, tmp_path
):
    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.models import AudioRef

    pipeline = await _synced(repo, make_pipeline)
    pipeline.audio_store = LocalAudioStore(tmp_path / "audio", "http://testserver")
    synth_calls: list[tuple] = []

    async def fake_synth(commune_code, risk, script, cache_sig, *, force=False):
        synth_calls.append((commune_code, script, cache_sig, force))
        return AudioRef(uri="local:x.mp3", url="http://testserver/audio/x.mp3")

    monkeypatch.setattr(pipeline, "_synthesize_audio", fake_synth)

    run = await run_watch(pipeline, COMMUNE, llm=_FailingLLM())

    assert len(synth_calls) == 1 and synth_calls[0][0] == COMMUNE and synth_calls[0][1]
    assert run.audio_url == "http://testserver/audio/x.mp3"
    assert run.audio_uri == "local:x.mp3"
    stored = await repo.get_agent_run(run.id)
    assert stored.audio_url == run.audio_url and stored.audio_uri == run.audio_uri


async def test_watch_run_audio_prep_failure_is_non_fatal(
    repo, make_pipeline, monkeypatch, tmp_path, caplog
):
    from mekong_shared.audio_store import LocalAudioStore

    pipeline = await _synced(repo, make_pipeline)
    pipeline.audio_store = LocalAudioStore(tmp_path / "audio", "http://testserver")

    async def broken_synth(*args, **kwargs):
        raise RuntimeError("tts down")

    monkeypatch.setattr(pipeline, "_synthesize_audio", broken_synth)
    with caplog.at_level("INFO", logger="mekongpulse.watch"):
        run = await run_watch(pipeline, COMMUNE, llm=_FailingLLM())
    assert run.status is AgentRunStatus.PENDING_APPROVAL
    assert run.audio_url is None and run.audio_uri is None
    assert "WATCH_AUDIO_PREP_FAILED" in caplog.text


async def test_prepare_commune_audio_never_calls_bulletin_build(
    repo, make_pipeline, monkeypatch, tmp_path
):
    import asyncio

    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.models import AudioRef

    pipeline = await _synced(repo, make_pipeline)
    pipeline.audio_store = LocalAudioStore(tmp_path / "audio", "http://testserver")

    class _SlowText:
        calls = 0

        async def generate(self, prompt):
            _SlowText.calls += 1
            await asyncio.sleep(30)
            raise RuntimeError("never")

    pipeline.bulletin._text = _SlowText()
    _forbid_bulletin_build(pipeline, monkeypatch)

    # Cache probe: cold store -> None, no synthesis.
    async def no_tts(*args, **kwargs):
        raise AssertionError("probe must not synthesize")

    monkeypatch.setattr(pipeline, "_synthesize_audio", no_tts)
    assert await pipeline.prepare_commune_audio(COMMUNE, None, synthesize=False) is None

    # Synthesize path goes through _synthesize_audio with the deterministic script.
    async def fake_synth(commune_code, risk, script, cache_sig, *, force=False):
        assert script and not any("a" <= ch.lower() <= "z" for ch in script)
        return AudioRef(uri=f"local:{cache_sig}.mp3", url="http://testserver/a.mp3")

    monkeypatch.setattr(pipeline, "_synthesize_audio", fake_synth)
    ref = await asyncio.wait_for(
        pipeline.prepare_commune_audio(COMMUNE, None, synthesize=True), timeout=2
    )
    assert ref is not None and ref.url == "http://testserver/a.mp3"
    assert _SlowText.calls == 0


async def test_prepare_commune_audio_probe_hits_cache_with_assess_signature(
    repo, make_pipeline, tmp_path
):
    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.pipeline import AUDIO_CACHE_VERSION, audio_cache_signature

    pipeline = await _synced(repo, make_pipeline)
    store = LocalAudioStore(tmp_path / "audio", "http://testserver")
    pipeline.audio_store = store

    commune = pipeline.gazetteer.get(COMMUNE)
    station = await repo.latest_observation(commune.nearest_station_id)
    weather = (await repo.latest_weather_by_province()).get(commune.province_code or "")
    risk = pipeline.classifier.classify(commune, station, weather)
    directives = pipeline.agri.evaluate(
        risk.tier,
        None,
        rain_48h_mm=weather.precipitation_48h_mm if weather else 0.0,
        soil_moisture_pct=weather.soil_moisture_pct if weather else None,
        lead_time_hours=risk.lead_time_hours,
        rain_7d_mm=weather.precipitation_7d_mm if weather else None,
        forecast_tier=risk.forecast_tier,
        forecast_lead_days=risk.forecast_lead_days,
    )
    sig = audio_cache_signature(COMMUNE, None, risk, station, weather, directives)
    await store.put(f"{COMMUNE}/{AUDIO_CACHE_VERSION}-{sig}.mp3", b"ID3fake", "audio/mpeg")

    ref = await pipeline.prepare_commune_audio(COMMUNE, None, synthesize=False)
    assert ref is not None and sig in ref.uri


async def test_prepare_commune_audio_without_store_or_observation_returns_none(
    repo, make_pipeline, tmp_path
):
    from mekong_shared.audio_store import LocalAudioStore

    pipeline = make_pipeline(repo)  # never synced: no stored observation
    assert await pipeline.prepare_commune_audio(COMMUNE, synthesize=True) is None  # no store
    pipeline.audio_store = LocalAudioStore(tmp_path / "audio", "http://testserver")

    async def no_mrc(*args, **kwargs):
        raise AssertionError("voice prep must not call MRC")

    pipeline.mrc.fetch_station = no_mrc  # type: ignore[method-assign]
    assert await pipeline.prepare_commune_audio(COMMUNE, synthesize=True) is None


async def test_cached_voice_note_probes_without_assess_or_polish(
    repo, make_pipeline, monkeypatch, tmp_path
):
    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.models import AudioRef
    from mekong_shared.watch import cached_voice_note

    pipeline = await _synced(repo, make_pipeline)
    pipeline.audio_store = LocalAudioStore(tmp_path / "audio", "http://testserver")
    _forbid_bulletin_build(pipeline, monkeypatch)

    async def no_assess(*args, **kwargs):
        raise AssertionError("cached_voice_note must not run a full assessment")

    monkeypatch.setattr(pipeline, "assess_commune", no_assess)
    seen: list[dict] = []

    async def fake_prepare(commune_code, crop_stage=None, **kwargs):
        seen.append({"code": commune_code, "stage": crop_stage, **kwargs})
        return AudioRef(uri="local:y.mp3", url="http://testserver/y.mp3")

    monkeypatch.setattr(pipeline, "prepare_commune_audio", fake_prepare)
    ref = await cached_voice_note(pipeline, COMMUNE)
    assert ref is not None and ref.uri == "local:y.mp3"
    assert seen == [{"code": COMMUNE, "stage": None, "synthesize": False}]


# ---- N7: narration and voice prep run concurrently --------------------------


async def test_watch_run_overlaps_narration_and_voice_prep(repo, make_pipeline, monkeypatch, tmp_path):
    import asyncio

    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.models import AudioRef

    pipeline = await _synced(repo, make_pipeline)
    pipeline.audio_store = LocalAudioStore(tmp_path / "audio", "http://testserver")
    narration_started = asyncio.Event()
    audio_started = asyncio.Event()

    class WaitingLLM:
        async def step(self, contents):
            narration_started.set()
            # Deadlocks (timeout) if voice prep only starts after narration ends.
            await asyncio.wait_for(audio_started.wait(), timeout=2)
            return StepResult(text="Review the draft.")

    async def fake_prepare(commune_code, crop_stage=None, **kwargs):
        audio_started.set()
        await asyncio.wait_for(narration_started.wait(), timeout=2)
        return AudioRef(uri="local:z.mp3", url="http://testserver/z.mp3")

    monkeypatch.setattr(pipeline, "prepare_commune_audio", fake_prepare)
    run = await run_watch(pipeline, COMMUNE, llm=WaitingLLM())
    assert run.error is None and run.rationale == "Review the draft."
    assert run.audio_uri == "local:z.mp3"


async def test_watch_run_unexpected_narration_error_degrades_to_fallback(repo, make_pipeline):
    pipeline = await _synced(repo, make_pipeline)

    class BrokenLLM:
        async def step(self, contents):
            raise RuntimeError("boom")

    run = await run_watch(pipeline, COMMUNE, llm=BrokenLLM())
    assert run.status is AgentRunStatus.PENDING_APPROVAL
    assert "unavailable" in run.rationale and run.error
    assert run.tool_calls == []


# ---- N2: shared publish_watch_run -------------------------------------------


def _publisher(result=None, exc: BaseException | None = None):
    posts: list[str] = []

    async def publish(text: str) -> dict:
        posts.append(text)
        if exc is not None:
            raise exc
        return result if result is not None else {"status": "posted", "message_id": 42}

    return publish, posts


async def _pending_run(repo, make_pipeline):
    pipeline = await _synced(repo, make_pipeline)
    run = await run_watch(pipeline, COMMUNE, llm=_FailingLLM())
    return pipeline, run


async def test_publish_watch_run_posts_caps_and_chains(repo, make_pipeline):
    from mekong_shared.audit import GENESIS_HASH
    from mekong_shared.watch import publish_watch_run

    pipeline, run = await _pending_run(repo, make_pipeline)
    publish, posts = _publisher()

    outcome = await publish_watch_run(
        pipeline, run.id, approved_by="officer@x", publisher=publish, english_text="Edited EN"
    )

    assert outcome.ok and outcome.error is None and outcome.already_status is None
    published = outcome.run
    assert published.status is AgentRunStatus.PUBLISHED
    assert len(posts) == 1 and "Edited EN" in posts[0]
    assert published.published_message_id == 42 and published.published_text == posts[0]
    assert published.approved_by == "officer@x" and published.approved_at is not None
    assert published.cap_xml and published.cap_valid is True and published.cap_identifier
    assert published.prev_audit_hash == GENESIS_HASH and published.audit_hash
    assert published.evidence_hash == run.evidence_hash
    assert (await repo.get_agent_run(run.id)).status is AgentRunStatus.PUBLISHED

    again = await publish_watch_run(pipeline, run.id, approved_by="o", publisher=publish)
    assert not again.ok and again.already_status == "published"
    assert again.error == "run is already published" and len(posts) == 1


async def test_publish_watch_run_not_found(repo, make_pipeline):
    from mekong_shared.watch import publish_watch_run

    pipeline = make_pipeline(repo)
    publish, posts = _publisher()
    outcome = await publish_watch_run(pipeline, "nope", approved_by="o", publisher=publish)
    assert outcome == type(outcome)(ok=False, run=None, error="watch run not found")
    assert posts == []


async def test_publish_watch_run_lost_claim_reports_status(repo, make_pipeline, monkeypatch):
    from mekong_shared.watch import publish_watch_run

    pipeline, run = await _pending_run(repo, make_pipeline)

    async def lost_claim(run_id):
        await repo.update_agent_run(run.model_copy(update={"status": AgentRunStatus.PUBLISHING}))

    monkeypatch.setattr(repo, "claim_agent_run_for_publish", lost_claim)
    publish, posts = _publisher()
    outcome = await publish_watch_run(pipeline, run.id, approved_by="o", publisher=publish)
    assert not outcome.ok and outcome.already_status == "publishing" and posts == []


async def test_publish_watch_run_failure_marks_failed_and_calls_hook(repo, make_pipeline):
    from mekong_shared.watch import publish_watch_run

    pipeline, run = await _pending_run(repo, make_pipeline)
    failures: list[tuple[str, str]] = []
    for publish, expected in (
        (_publisher({"status": "error", "detail": "chat not found"})[0], "chat not found"),
        (_publisher(exc=RuntimeError("network down"))[0], "network down"),
    ):
        await repo.update_agent_run(run)  # back to pending
        outcome = await publish_watch_run(
            pipeline,
            run.id,
            approved_by="o",
            publisher=publish,
            on_publish_failed=lambda r, d: failures.append((r.id, d)),
        )
        assert not outcome.ok and expected in outcome.error
        assert outcome.run.status is AgentRunStatus.FAILED
        stored = await repo.get_agent_run(run.id)
        assert stored.status is AgentRunStatus.FAILED and expected in stored.error
        assert stored.cap_xml is None and stored.audit_hash is None
    assert [d for _, d in failures] == ["chat not found", "network down"]


async def test_publish_watch_run_audit_persist_failure_is_not_stuck_publishing(
    repo, make_pipeline, monkeypatch, caplog
):
    from mekong_shared.watch import publish_watch_run

    pipeline, run = await _pending_run(repo, make_pipeline)

    async def broken_audit(claimed, finalize):
        raise RuntimeError("audit lock lost")

    monkeypatch.setattr(repo, "publish_agent_run_audited", broken_audit)
    publish, posts = _publisher()
    caplog.set_level("INFO")
    outcome = await publish_watch_run(pipeline, run.id, approved_by="o@x", publisher=publish)

    assert outcome.ok and len(posts) == 1
    assert outcome.run.status is AgentRunStatus.PUBLISHED
    stored = await repo.get_agent_run(run.id)
    assert stored.status is AgentRunStatus.PUBLISHED
    assert stored.published_message_id == 42 and stored.published_text == posts[0]
    assert stored.approved_by == "o@x" and stored.published_at is not None
    assert stored.error.startswith("audit_persist_failed: audit lock lost")
    assert "WATCH_AUDIT_PERSIST_FAILED" in caplog.text

    again = await publish_watch_run(pipeline, run.id, approved_by="o", publisher=publish)
    assert not again.ok and again.already_status == "published" and len(posts) == 1


async def test_publish_watch_run_pins_cap_to_approved_tier(repo, make_pipeline, caplog):
    from mekong_shared.models import RiskTier
    from mekong_shared.watch import publish_watch_run

    pipeline, run = await _pending_run(repo, make_pipeline)
    stored = await repo.get_commune_risk(COMMUNE)
    drifted = next(t for t in RiskTier if t != run.current_tier)
    await repo.save_commune_risks([stored.model_copy(update={"tier": drifted})])

    with caplog.at_level("INFO", logger="mekongpulse.watch"):
        outcome = await publish_watch_run(
            pipeline, run.id, approved_by="o", publisher=_publisher()[0]
        )
    assert outcome.ok and "WATCH_CAP_TIER_DRIFT" in caplog.text
    assert run.current_tier.value in outcome.run.cap_identifier
    assert drifted.value not in outcome.run.cap_identifier


async def test_publish_watch_run_rejects_empty_khmer(repo, make_pipeline):
    from mekong_shared.watch import publish_watch_run

    pipeline, run = await _pending_run(repo, make_pipeline)
    await repo.update_agent_run(run.model_copy(update={"draft_khmer": "   "}))
    publish, posts = _publisher()
    outcome = await publish_watch_run(pipeline, run.id, approved_by="o", publisher=publish)
    assert not outcome.ok and outcome.error == "the Khmer draft is empty" and posts == []
    assert (await repo.get_agent_run(run.id)).status is AgentRunStatus.PENDING_APPROVAL


# ---- shared voice follow-up resolution --------------------------------------


async def test_resolve_watch_audio_prefers_uri_then_https_url_then_cache(
    repo, make_pipeline, monkeypatch, tmp_path
):
    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.watch import resolve_watch_audio

    pipeline, run = await _pending_run(repo, make_pipeline)
    store = LocalAudioStore(tmp_path / "audio", "http://testserver")
    pipeline.audio_store = store
    ref = await store.put("voice/a.mp3", b"ID3-bytes")

    assert await resolve_watch_audio(pipeline, run.model_copy(update={"audio_uri": ref.uri})) == b"ID3-bytes"
    https = run.model_copy(update={"audio_url": "https://cdn.test/a.mp3"})
    assert await resolve_watch_audio(pipeline, https) == "https://cdn.test/a.mp3"

    async def fake_prepare(commune_code, crop_stage=None, **kwargs):
        assert kwargs == {"synthesize": False}
        return ref

    monkeypatch.setattr(pipeline, "prepare_commune_audio", fake_prepare)
    plain = run.model_copy(update={"audio_url": "http://insecure/a.mp3", "audio_uri": None})
    assert await resolve_watch_audio(pipeline, plain) == b"ID3-bytes"

    async def miss(*args, **kwargs):
        return None

    monkeypatch.setattr(pipeline, "prepare_commune_audio", miss)
    assert await resolve_watch_audio(pipeline, plain) is None
    pipeline.audio_store = None
    assert await resolve_watch_audio(pipeline, plain) is None
