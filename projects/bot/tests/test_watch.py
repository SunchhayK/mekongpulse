"""Officer watch runs in Telegram: allowlist, draft, approve, reject."""

from __future__ import annotations

from datetime import datetime, timezone

from mekong_shared.adk_agent import ScriptedLLM, StepResult
from mekong_shared.models import CommuneRisk, FloodReason, RiskTier

from mekong_bot.service import BotService

COMMUNE = "030502"


async def _seed_risk(repo) -> None:
    await repo.save_commune_risks(
        [
            CommuneRisk(
                commune_code=COMMUNE,
                commune_name_kh="កំពង់ចាម",
                commune_name_en="Kampong Cham",
                province="Kampong Cham",
                tier=RiskTier.WARNING,
                score=70,
                reason=FloodReason.RIVER_OVERFLOW,
                lead_time_hours=35,
                station_id="019802",
                station_level_m=15.5,
                updated_at=datetime.now(timezone.utc),
            )
        ]
    )


async def test_watch_without_query_lists_top_risks(settings, pipeline, repo):
    await _seed_risk(repo)
    await repo.save_commune_risks(
        [
            CommuneRisk(
                commune_code="030101",
                commune_name_kh="បាធាយ",
                commune_name_en="Batheay",
                province="Kampong Cham",
                tier=RiskTier.DANGER,
                score=95,
                reason=FloodReason.RIVER_OVERFLOW,
                lead_time_hours=0,
                station_id="019802",
                station_level_m=15.9,
                updated_at=datetime.now(timezone.utc),
            )
        ]
    )
    settings = settings.model_copy(update={"officer_telegram_ids": "123"})
    service = BotService(settings, pipeline, repo)

    reply = await service.watch("123", "")

    assert "Choose a commune" in reply.text
    assert reply.buttons is not None
    callback_data = [row[0][1] for row in reply.buttons]
    assert "watch:pick:030101" in callback_data  # DANGER first
    assert "watch:pick:030502" in callback_data
    assert "watch:menu" in callback_data


async def test_watch_pick_callback_creates_run_with_approval_buttons(settings, pipeline, repo):
    await _seed_risk(repo)
    settings = settings.model_copy(update={"officer_telegram_ids": "123"})
    service = BotService(
        settings,
        pipeline,
        repo,
        llm=ScriptedLLM([StepResult(text="Review the warning draft.")]),
        publisher=lambda text: _noop_publish(text),
    )

    reply = await service.callback("123", "watch:pick:030502")

    assert reply.edit is True
    assert reply.buttons is not None
    assert reply.buttons[0][0][1].startswith("watch:approve:")
    runs = await repo.list_agent_runs()
    assert runs and runs[0].commune_code == COMMUNE


async def _noop_publish(text: str) -> dict:
    return {"message_id": 1}


def test_command_menu_lists_the_officer_commands():
    from mekong_bot.main import OFFICER_COMMANDS

    names = {command.command for command in OFFICER_COMMANDS}
    assert {"watch", "risk", "report", "mysubs", "subscribe", "digest", "help"} <= names


async def test_watch_requires_officer_allowlist(settings, pipeline, repo):
    service = BotService(settings, pipeline, repo)
    reply = await service.watch("123", COMMUNE)
    assert "not enabled" in reply.text.lower()
    assert reply.buttons is None


async def test_watch_approve_publishes(settings, pipeline, repo):
    await _seed_risk(repo)
    settings = settings.model_copy(
        update={
            "officer_telegram_ids": "123",
            "telegram_broadcast_channel_id": "-1001234567890",
        }
    )
    sent: list[str] = []

    async def publish(text: str) -> dict:
        sent.append(text)
        return {"message_id": 7}

    service = BotService(
        settings,
        pipeline,
        repo,
        llm=ScriptedLLM([StepResult(text="The station is above the alarm stage; review the draft.")]),
        publisher=publish,
    )
    reply = await service.watch("123", COMMUNE)
    assert reply.buttons is not None
    run_id = reply.buttons[0][0][1].split(":")[2]

    approved = await service.callback("123", f"watch:approve:{run_id}")
    assert "Published" in approved.text
    assert approved.edit is True

    run = await repo.get_agent_run(run_id)
    assert run is not None
    assert run.status.value == "published"
    assert run.published_message_id == 7
    assert sent and run.draft_khmer in sent[0]


async def test_watch_reject_keeps_it_private(settings, pipeline, repo):
    await _seed_risk(repo)
    settings = settings.model_copy(update={"officer_telegram_ids": "123"})
    sent: list[str] = []

    async def publish(text: str) -> dict:
        sent.append(text)
        return {"message_id": 7}

    service = BotService(
        settings,
        pipeline,
        repo,
        llm=ScriptedLLM([StepResult(text="Review the warning draft.")]),
        publisher=publish,
    )
    reply = await service.watch("123", COMMUNE)
    run_id = reply.buttons[0][0][1].split(":")[2]

    rejected = await service.callback("123", f"watch:reject:{run_id}")
    assert "rejected" in rejected.text.lower()
    run = await repo.get_agent_run(run_id)
    assert run is not None and run.status.value == "rejected"
    assert sent == []


async def test_watch_callback_rejects_non_officer(settings, pipeline, repo):
    await _seed_risk(repo)
    settings = settings.model_copy(update={"officer_telegram_ids": "123"})
    service = BotService(
        settings,
        pipeline,
        repo,
        llm=ScriptedLLM([StepResult(text="Review the warning draft.")]),
    )
    reply = await service.watch("123", COMMUNE)
    run_id = reply.buttons[0][0][1].split(":")[2]

    denied = await service.callback("999", f"watch:reject:{run_id}")
    assert "not enabled" in denied.text.lower()
    run = await repo.get_agent_run(run_id)
    assert run is not None and run.status.value == "pending_approval"


async def test_watch_by_commune_name_and_disambiguation(settings, pipeline, repo):
    """BUG-09: `/watch <commune name>` searches gazetteer and disambiguates multi-matches."""
    await _seed_risk(repo)
    settings = settings.model_copy(update={"officer_telegram_ids": "123"})
    service = BotService(
        settings,
        pipeline,
        repo,
        llm=ScriptedLLM([StepResult(text="Review the warning draft.")]),
    )

    # 0 matches -> not found
    missing = await service.watch("123", "NoSuchCommuneXYZ")
    assert "Could not find" in missing.text

    # Multiple matches ("Koh Thom") -> inline disambiguation buttons with watch_pick:<code>
    multi = await service.watch("123", "Koh Thom")
    assert multi.buttons is not None
    cb_data = [row[0][1] for row in multi.buttons]
    assert len(cb_data) >= 2
    assert all(item.startswith("watch_pick:") for item in cb_data)

    # Tapping watch_pick:<code> runs watch for that commune
    picked = await service.callback("123", f"watch_pick:{COMMUNE}")
    assert picked.edit is True
    assert picked.buttons is not None
    assert picked.buttons[0][0][1].startswith("watch:approve:")

    # Single match by name ("Batheay" or exact unique name) -> runs watch or disambiguates cleanly
    batheay = await service.watch("123", "Batheay")
    assert "Could not find" not in batheay.text
    assert batheay.buttons is not None


# ---- N2: Telegram approval goes through the shared publish_watch_run ---------


async def _approvable(settings, pipeline, repo, *, audio_publisher=None):
    await _seed_risk(repo)
    settings = settings.model_copy(update={"officer_telegram_ids": "123"})
    posts: list[str] = []

    async def publish(text: str) -> dict:
        posts.append(text)
        return {"message_id": 11}

    service = BotService(
        settings,
        pipeline,
        repo,
        llm=ScriptedLLM([StepResult(text="Review the warning draft.")]),
        publisher=publish,
        audio_publisher=audio_publisher,
    )
    reply = await service.watch("123", COMMUNE)
    run_id = reply.buttons[0][0][1].split(":")[2]
    return service, run_id, posts


def _audit_record(run):
    from mekong_shared.audit import build_approval_audit

    return build_approval_audit(
        run_id=run.id,
        commune_code=run.commune_code,
        tier=run.current_tier.value,
        approved_by=run.approved_by,
        approved_at=run.approved_at,
        draft_khmer=run.draft_khmer,
        evidence_hash=run.evidence_hash,
        prev_hash=run.prev_audit_hash,
        cap_xml=run.cap_xml,
    )


async def test_watch_approve_exports_cap_and_audit_chain(settings, pipeline, repo):
    from mekong_shared.audit import GENESIS_HASH, verify_audit_chain

    service, run_id, posts = await _approvable(settings, pipeline, repo)

    reply = await service.callback("123", f"watch:approve:{run_id}")

    assert "Published" in reply.text and "#11" in reply.text
    run = await repo.get_agent_run(run_id)
    assert run.status.value == "published" and len(posts) == 1
    assert run.approved_by == "telegram:123"
    assert run.cap_xml and run.cap_valid is True and run.cap_identifier
    assert run.evidence_hash and run.prev_audit_hash == GENESIS_HASH
    record = _audit_record(run)
    assert record.record_hash == run.audit_hash
    assert verify_audit_chain([record]) == (True, [])


async def test_watch_approve_chains_onto_existing_audit_head(settings, pipeline, repo):
    from uuid import uuid4

    from mekong_shared.audit import verify_audit_chain
    from mekong_shared.models import AgentRunStatus

    service, first_id, _ = await _approvable(settings, pipeline, repo)
    await service.callback("123", f"watch:approve:{first_id}")
    first = await repo.get_agent_run(first_id)

    pending = await repo.get_agent_run(first_id)
    second = pending.model_copy(
        update={
            "id": uuid4().hex,
            "status": AgentRunStatus.PENDING_APPROVAL,
            "approved_at": None,
            "approved_by": None,
            "published_at": None,
            "audit_hash": None,
            "prev_audit_hash": None,
            "cap_xml": None,
            "cap_valid": None,
            "cap_identifier": None,
        }
    )
    await repo.add_agent_run(second)

    reply = await service.callback("123", f"watch:approve:{second.id}")

    assert "Published" in reply.text
    second = await repo.get_agent_run(second.id)
    assert second.prev_audit_hash == first.audit_hash  # no fork
    records = [_audit_record(first), _audit_record(second)]
    assert verify_audit_chain(records) == (True, [])


async def test_watch_approve_sends_voice_note_and_stamps_audio_sent(settings, pipeline, repo):
    sent: list[tuple[str, bytes | str]] = []

    async def audio_publisher(run, audio) -> bool:
        sent.append((run.id, audio))
        return True

    service, run_id, _ = await _approvable(
        settings, pipeline, repo, audio_publisher=audio_publisher
    )
    ref = await pipeline.audio_store.put("watch/test.mp3", b"ID3-khmer-voice")
    run = await repo.get_agent_run(run_id)
    await repo.update_agent_run(run.model_copy(update={"audio_uri": ref.uri}))
    llm_calls_before = len(service.llm.contents_seen)

    reply = await service.callback("123", f"watch:approve:{run_id}")

    assert "Published" in reply.text
    assert sent == [(run_id, b"ID3-khmer-voice")]
    assert len(service.llm.contents_seen) == llm_calls_before  # zero LLM calls
    run = await repo.get_agent_run(run_id)
    assert run.status.value == "published" and run.audio_sent_at is not None


async def test_watch_approve_survives_voice_failure_or_timeout(settings, pipeline, repo, monkeypatch):
    import asyncio

    import mekong_bot.service as service_mod

    async def boom(run, audio) -> bool:
        raise RuntimeError("telegram down")

    service, run_id, _ = await _approvable(settings, pipeline, repo, audio_publisher=boom)
    ref = await pipeline.audio_store.put("watch/fail.mp3", b"ID3")
    run = await repo.get_agent_run(run_id)
    await repo.update_agent_run(run.model_copy(update={"audio_uri": ref.uri}))

    reply = await service.callback("123", f"watch:approve:{run_id}")
    assert "Published" in reply.text
    run = await repo.get_agent_run(run_id)
    assert run.status.value == "published" and run.audio_sent_at is None

    # Timeout: a hung voice upload is cut off and the approval still lands.
    async def hang(run, audio) -> bool:
        await asyncio.sleep(10)
        return True

    real_wait_for = asyncio.wait_for
    monkeypatch.setattr(
        service_mod.asyncio, "wait_for", lambda aw, timeout: real_wait_for(aw, timeout=0.01)
    )
    service2, run_id2, _ = await _approvable(settings, pipeline, repo, audio_publisher=hang)
    run2 = await repo.get_agent_run(run_id2)
    await repo.update_agent_run(run2.model_copy(update={"audio_uri": ref.uri}))

    reply = await service2.callback("123", f"watch:approve:{run_id2}")
    assert "Published" in reply.text
    run2 = await repo.get_agent_run(run_id2)
    assert run2.status.value == "published" and run2.audio_sent_at is None
