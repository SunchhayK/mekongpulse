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


async def test_watch_run_attaches_cached_voice_note_without_synthesis(
    repo, make_pipeline, monkeypatch, tmp_path
):
    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.models import AudioRef

    pipeline = await _synced(repo, make_pipeline)
    pipeline.audio_store = LocalAudioStore(tmp_path / "audio", "http://testserver")

    async def no_tts(*args, **kwargs):
        raise AssertionError("run_watch must never synthesize audio")

    monkeypatch.setattr(pipeline, "_synthesize_audio", no_tts)

    class FailingLLM:
        async def step(self, contents):
            raise AdvisorUnavailable("provider unavailable")

    # Cold cache: probe finds nothing.
    cold = await run_watch(pipeline, COMMUNE, llm=FailingLLM())
    assert cold.audio_url is None

    original = pipeline.assess_commune

    async def warm_assess(*args, **kwargs):
        result = await original(*args, **kwargs)
        return result.model_copy(
            update={"audio": AudioRef(uri="local:x.mp3", url="http://testserver/audio/x.mp3")}
        )

    monkeypatch.setattr(pipeline, "assess_commune", warm_assess)
    warm = await run_watch(pipeline, COMMUNE, llm=FailingLLM())
    assert warm.audio_url == "http://testserver/audio/x.mp3"
