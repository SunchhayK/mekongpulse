"""Watch approval: CAP 1.2 export, SHA-256 audit chain, voice follow-up, channel info."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest
from mekong_shared.audit import GENESIS_HASH
from mekong_shared.cap import CAP_NAMESPACE, validate_cap_xml
from support import healthy_handlers, running_client, weather_payload

AUTH = {"X-Officer-Token": "test-admin"}


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple[object, str]] = []
        self.audio: list[dict] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=42)

    async def send_audio(self, chat_id, audio, **kwargs):
        self.audio.append({"chat_id": chat_id, "audio": audio, **kwargs})
        return SimpleNamespace(message_id=43)


def _assert_named_mp3(sent: dict, content: bytes, commune_code: str) -> None:
    """Bytes go up as a named .mp3 InputFile, never as application.octet-stream."""
    from telegram import InputFile

    audio = sent["audio"]
    assert isinstance(audio, InputFile)
    assert audio.filename == f"mekongpulse-{commune_code}.mp3"
    assert audio.mimetype == "audio/mpeg"
    assert audio.input_file_content == content
    assert sent["title"].startswith("MekongPulse · ")
    assert sent["performer"] == "MekongPulse (មេគង្គភលស៍)"


class FakeTelegramApp:
    def __init__(self) -> None:
        self.bot = FakeBot()


async def _client(repo, settings, make_pipeline, make_app, **overrides):
    pipeline = make_pipeline(repo, healthy_handlers(), weather_payload(0.0))
    await pipeline.sync()
    app_settings = settings.model_copy(
        update={
            "admin_token": "test-admin",
            "telegram_broadcast_channel_id": "-1001234567890",
            **overrides,
        }
    )
    telegram_app = FakeTelegramApp()
    app = make_app(
        repository=repo,
        pipeline=pipeline,
        settings_override=app_settings,
        telegram_app=telegram_app,
    )
    return app, telegram_app, pipeline


@pytest.fixture
async def cap_client(repo, settings, make_pipeline, make_app):
    app, telegram_app, pipeline = await _client(repo, settings, make_pipeline, make_app)
    async with running_client(app) as client:
        yield client, telegram_app, pipeline


async def _create_and_approve(client, code: str = "030502") -> dict:
    created = await client.post("/api/v1/watch/runs", json={"commune_code": code}, headers=AUTH)
    assert created.status_code == 200
    run = created.json()["run"]
    assert run["evidence_hash"] and len(run["evidence_hash"]) == 64
    approved = await client.post(f"/api/v1/watch/runs/{run['id']}/approve", json={}, headers=AUTH)
    assert approved.status_code == 200
    return approved.json()["run"]


async def test_approval_emits_valid_cap_and_genesis_audit(cap_client):
    client, _, _ = cap_client
    run = await _create_and_approve(client)
    assert run["status"] == "published"
    assert run["cap_valid"] is True
    assert run["cap_identifier"].startswith("mekongpulse-030502-")
    result = validate_cap_xml(run["cap_xml"])
    assert result.valid, result.errors
    root = ET.fromstring(run["cap_xml"])
    assert root.tag == f"{{{CAP_NAMESPACE}}}alert"
    assert run["prev_audit_hash"] == GENESIS_HASH
    assert len(run["audit_hash"]) == 64


async def test_cap_xml_endpoint(cap_client):
    client, _, _ = cap_client
    run = await _create_and_approve(client)
    path = f"/api/v1/watch/runs/{run['id']}/cap.xml"
    assert (await client.get(path)).status_code == 401
    resp = await client.get(path, headers=AUTH)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/xml")
    assert resp.headers["x-cap-valid"] == "true"
    assert f'filename="{run["cap_identifier"]}.xml"' in resp.headers["content-disposition"]
    assert resp.text == run["cap_xml"]


async def test_cap_xml_404_before_approval_and_for_unknown_run(cap_client):
    client, _, _ = cap_client
    created = await client.post(
        "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
    )
    run_id = created.json()["run"]["id"]
    assert (await client.get(f"/api/v1/watch/runs/{run_id}/cap.xml", headers=AUTH)).status_code == 404
    assert (await client.get("/api/v1/watch/runs/nope/cap.xml", headers=AUTH)).status_code == 404


async def test_audit_chain_links_multiple_approvals(cap_client):
    client, _, _ = cap_client
    empty = await client.get("/api/v1/watch/audit-chain", headers=AUTH)
    assert empty.status_code == 200
    assert empty.json() == {"valid": True, "errors": [], "count": 0, "records": []}

    first = await _create_and_approve(client)
    second = await _create_and_approve(client)
    third = await _create_and_approve(client, code="030502")
    assert second["prev_audit_hash"] == first["audit_hash"]
    assert third["prev_audit_hash"] == second["audit_hash"]

    chain = (await client.get("/api/v1/watch/audit-chain", headers=AUTH)).json()
    assert chain["valid"] is True, chain["errors"]
    assert chain["count"] == 3
    assert [r["run_id"] for r in chain["records"]] == [first["id"], second["id"], third["id"]]
    assert chain["records"][0]["prev_hash"] == GENESIS_HASH


async def test_audit_chain_detects_tampered_draft(cap_client, repo):
    client, _, _ = cap_client
    first = await _create_and_approve(client)
    await _create_and_approve(client)
    stored = await repo.get_agent_run(first["id"])
    await repo.update_agent_run(stored.model_copy(update={"draft_khmer": "tampered"}))
    chain = (await client.get("/api/v1/watch/audit-chain", headers=AUTH)).json()
    assert chain["valid"] is False
    assert any("tampered" in e for e in chain["errors"])


async def test_audit_chain_requires_officer(cap_client):
    client, _, _ = cap_client
    assert (await client.get("/api/v1/watch/audit-chain")).status_code == 401


async def test_approve_sends_voice_note_when_cached(cap_client, monkeypatch, tmp_path):
    client, telegram, pipeline = cap_client
    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.models import AudioRef

    import mekong_shared.watch as shared_watch

    pipeline.audio_store = LocalAudioStore(tmp_path / "voice", "http://testserver")
    await pipeline.audio_store.put("030502/test.mp3", b"ID3fake", "audio/mpeg")

    async def fake_probe(_pipeline, code, *, timeout=3.0):
        return AudioRef(uri="local:030502/test.mp3", url="http://testserver/audio/030502/test.mp3")

    monkeypatch.setattr(shared_watch, "cached_voice_note", fake_probe)
    run = await _create_and_approve(client)
    assert run["status"] == "published"
    assert len(telegram.bot.audio) == 1
    _assert_named_mp3(telegram.bot.audio[0], b"ID3fake", "030502")
    assert telegram.bot.audio[0]["chat_id"] == "-1001234567890"


async def test_audio_failure_never_fails_publish(cap_client, monkeypatch):
    client, telegram, _ = cap_client
    import mekong_shared.watch as shared_watch

    async def boom(*args, **kwargs):
        raise RuntimeError("tts cold")

    monkeypatch.setattr(shared_watch, "cached_voice_note", boom)
    run = await _create_and_approve(client)
    assert run["status"] == "published"
    assert telegram.bot.audio == []
    assert telegram.bot.sent


async def test_channel_info_numeric_id_without_invite(cap_client):
    client, _, _ = cap_client
    resp = await client.get("/api/v1/watch/channel-info")
    assert resp.status_code == 200
    assert resp.json() == {
        "configured": True,
        "channel_label": None,
        "join_url": None,
        "exercise_channel_configured": False,
    }


async def test_channel_info_handle_and_invite(repo, settings, make_pipeline, make_app):
    app, _, _ = await _client(
        repo, settings, make_pipeline, make_app, telegram_broadcast_channel_id="@mekongpulse_alerts"
    )
    async with running_client(app) as client:
        body = (await client.get("/api/v1/watch/channel-info")).json()
    assert body == {
        "configured": True,
        "channel_label": "@mekongpulse_alerts",
        "join_url": "https://t.me/mekongpulse_alerts",
        "exercise_channel_configured": False,
    }

    app, _, _ = await _client(
        repo,
        settings,
        make_pipeline,
        make_app,
        telegram_channel_invite_url="https://t.me/+AbCdEf",
    )
    async with running_client(app) as client:
        body = (await client.get("/api/v1/watch/channel-info")).json()
    assert body["join_url"] == "https://t.me/+AbCdEf"
    assert "token" not in str(body).lower()


# --- F5: fork-proof chain + frozen CAP tier ----------------------------------------


async def test_concurrent_approvals_keep_audit_chain_unbroken(cap_client):
    import asyncio

    client, _, _ = cap_client
    run_ids = []
    for _ in range(5):
        created = await client.post(
            "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
        )
        run_ids.append(created.json()["run"]["id"])

    responses = await asyncio.gather(
        *(
            client.post(f"/api/v1/watch/runs/{rid}/approve", json={}, headers=AUTH)
            for rid in run_ids
        )
    )
    assert [r.status_code for r in responses] == [200] * 5

    chain = (await client.get("/api/v1/watch/audit-chain", headers=AUTH)).json()
    assert chain["valid"] is True, chain["errors"]
    assert chain["errors"] == []
    assert chain["count"] == 5
    prev_hashes = [r["prev_hash"] for r in chain["records"]]
    assert prev_hashes[0] == GENESIS_HASH
    assert len(set(prev_hashes)) == 5  # no fork: every link has a distinct parent


async def test_cap_tier_frozen_to_approved_tier_on_drift(cap_client, repo):
    from mekong_shared.cap import cap_parameters_for
    from mekong_shared.models import RiskTier

    client, _, _ = cap_client
    created = await client.post(
        "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
    )
    run = created.json()["run"]
    approved_tier = RiskTier(run["current_tier"])
    drifted_tier = RiskTier.NORMAL if approved_tier is RiskTier.DANGER else RiskTier.DANGER
    stored = await repo.get_commune_risk("030502")
    await repo.save_commune_risks([stored.model_copy(update={"tier": drifted_tier})])

    resp = await client.post(f"/api/v1/watch/runs/{run['id']}/approve", json={}, headers=AUTH)
    assert resp.status_code == 200
    published = resp.json()["run"]
    assert published["cap_valid"] is True

    expected = cap_parameters_for(stored.model_copy(update={"tier": approved_tier}))
    drifted = cap_parameters_for(stored.model_copy(update={"tier": drifted_tier}))
    assert expected != drifted
    ns = {"cap": CAP_NAMESPACE}
    info = ET.fromstring(published["cap_xml"]).find("cap:info", ns)
    got = tuple(info.findtext(f"cap:{tag}", namespaces=ns) for tag in ("urgency", "severity", "certainty"))
    assert got == expected


async def test_cap_still_emitted_when_risk_row_missing(cap_client, repo):
    client, _, _ = cap_client
    created = await client.post(
        "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
    )
    run_id = created.json()["run"]["id"]
    repo.risks.pop("030502")
    resp = await client.post(f"/api/v1/watch/runs/{run_id}/approve", json={}, headers=AUTH)
    assert resp.status_code == 200
    published = resp.json()["run"]
    assert published["cap_xml"]
    assert validate_cap_xml(published["cap_xml"]).valid


# --- F1: zero-LLM background voice follow-up ---------------------------------------


async def test_audio_followup_uses_stored_audio_uri_and_stamps_sent_at(
    cap_client, repo, monkeypatch, tmp_path
):
    from mekong_shared.audio_store import LocalAudioStore

    import mekong_shared.watch as shared_watch

    client, telegram, pipeline = cap_client
    pipeline.audio_store = LocalAudioStore(tmp_path / "voice", "http://testserver")
    await pipeline.audio_store.put("030502/stored.mp3", b"ID3stored", "audio/mpeg")

    async def no_llm(*args, **kwargs):
        raise AssertionError("assess_commune must not run during the audio follow-up")

    async def no_probe(*args, **kwargs):
        raise AssertionError("cache probe must not run when audio_uri is stored")

    created = await client.post(
        "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
    )
    run_id = created.json()["run"]["id"]
    stored = await repo.get_agent_run(run_id)
    await repo.update_agent_run(
        stored.model_copy(update={"audio_uri": "local:030502/stored.mp3"})
    )
    monkeypatch.setattr(pipeline, "assess_commune", no_llm)
    monkeypatch.setattr(shared_watch, "cached_voice_note", no_probe)

    resp = await client.post(f"/api/v1/watch/runs/{run_id}/approve", json={}, headers=AUTH)
    assert resp.status_code == 200
    assert resp.json()["run"]["audio_sent_at"] is None  # follow-up is a background task

    assert len(telegram.bot.audio) == 1
    _assert_named_mp3(telegram.bot.audio[0], b"ID3stored", "030502")
    persisted = await repo.get_agent_run(run_id)
    assert persisted.audio_sent_at is not None
    assert persisted.status.value == "published"
    assert persisted.audit_hash  # stamping audio_sent_at keeps the audit fields


async def test_audio_followup_direct_https_url_without_store(cap_client, repo):
    from mekong_shared.models import AgentRun

    import mekong_backend.routers.watch as watch_router

    client, telegram, _ = cap_client
    app = client._transport.app
    run = await _create_and_approve(client)
    telegram.bot.audio.clear()
    model = AgentRun.model_validate(run).model_copy(
        update={"audio_uri": None, "audio_url": "https://cdn.test/a.mp3", "audio_sent_at": None}
    )
    await watch_router._send_audio_followup(app, model)
    assert telegram.bot.audio[0]["audio"] == "https://cdn.test/a.mp3"
    assert (await repo.get_agent_run(model.id)).audio_sent_at is not None


async def test_audio_followup_skips_stamp_when_nothing_sent(cap_client, repo, monkeypatch):
    import mekong_shared.watch as shared_watch

    client, telegram, _ = cap_client

    async def miss(*args, **kwargs):
        return None

    monkeypatch.setattr(shared_watch, "cached_voice_note", miss)
    run = await _create_and_approve(client)
    assert telegram.bot.audio == []
    assert (await repo.get_agent_run(run["id"])).audio_sent_at is None


# --- F6: channel join-link discovery -------------------------------------------------


class ChatBot(FakeBot):
    def __init__(self, chats: dict) -> None:
        super().__init__()
        self.chats = chats
        self.lookups: list[str] = []

    async def get_chat(self, chat_id):
        self.lookups.append(chat_id)
        chat = self.chats.get(chat_id)
        if chat is None:
            raise RuntimeError("Chat not found")
        return chat


async def _channel_client(repo, settings, make_pipeline, make_app, channel: str, chats: dict):
    app, telegram, _ = await _client(
        repo, settings, make_pipeline, make_app, telegram_broadcast_channel_id=channel
    )
    telegram.bot = ChatBot(chats)
    return app, telegram.bot


async def test_channel_info_discovers_invite_link_for_bare_numeric_id(
    repo, settings, make_pipeline, make_app
):
    chat = SimpleNamespace(username=None, invite_link="https://t.me/+Secret123", title="Mekong Alerts")
    app, bot = await _channel_client(
        repo, settings, make_pipeline, make_app, "4378634393", {"-1004378634393": chat}
    )
    async with running_client(app) as client:
        first = (await client.get("/api/v1/watch/channel-info")).json()
        second = (await client.get("/api/v1/watch/channel-info")).json()
    assert first == {
        "configured": True,
        "channel_label": "Mekong Alerts",
        "join_url": "https://t.me/+Secret123",
        "exercise_channel_configured": False,
    }
    assert second == first
    assert bot.lookups == ["4378634393", "-1004378634393"]  # cached after first hit


async def test_channel_info_discovers_public_username(repo, settings, make_pipeline, make_app):
    chat = SimpleNamespace(username="mekong_pulse", invite_link=None, title="Mekong")
    app, bot = await _channel_client(
        repo, settings, make_pipeline, make_app, "-1001234567890", {"-1001234567890": chat}
    )
    async with running_client(app) as client:
        body = (await client.get("/api/v1/watch/channel-info")).json()
    assert body == {
        "configured": True,
        "channel_label": "@mekong_pulse",
        "join_url": "https://t.me/mekong_pulse",
        "exercise_channel_configured": False,
    }
    assert bot.lookups == ["-1001234567890"]  # negative id: no -100 retry


async def test_channel_info_lookup_failure_is_non_fatal_and_cached(
    repo, settings, make_pipeline, make_app
):
    app, bot = await _channel_client(repo, settings, make_pipeline, make_app, "4378634393", {})
    async with running_client(app) as client:
        body = (await client.get("/api/v1/watch/channel-info")).json()
        await client.get("/api/v1/watch/channel-info")
    assert body == {
        "configured": True,
        "channel_label": None,
        "join_url": None,
        "exercise_channel_configured": False,
    }
    assert bot.lookups == ["4378634393", "-1004378634393"]


async def test_channel_info_skips_lookup_when_handle_configured(
    repo, settings, make_pipeline, make_app
):
    app, bot = await _channel_client(
        repo, settings, make_pipeline, make_app, "@mekongpulse_alerts", {}
    )
    async with running_client(app) as client:
        body = (await client.get("/api/v1/watch/channel-info")).json()
    assert body["join_url"] == "https://t.me/mekongpulse_alerts"
    assert bot.lookups == []


# --- public CAP distribution ----------------------------------------------------------


async def test_public_cap_feed_lists_published_alerts_without_auth(cap_client):
    client, _, _ = cap_client
    run = await _create_and_approve(client)
    await client.post("/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH)

    resp = await client.get("/api/v1/cap/feed.xml")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/atom+xml")
    atom = "{http://www.w3.org/2005/Atom}"
    root = ET.fromstring(resp.text)
    assert root.tag == f"{atom}feed"
    entries = root.findall(f"{atom}entry")
    assert len(entries) == 1  # pending draft is not listed
    hrefs = [link.get("href") for link in entries[0].findall(f"{atom}link")]
    assert f"http://testserver/api/v1/cap/{run['cap_identifier']}.xml" in hrefs
    self_link = [l.get("href") for l in root.findall(f"{atom}link") if l.get("rel") == "self"]
    assert self_link == ["http://testserver/api/v1/cap/feed.xml"]


async def test_public_cap_feed_empty_is_valid(cap_client):
    client, _, _ = cap_client
    resp = await client.get("/api/v1/cap/feed.xml")
    assert resp.status_code == 200
    root = ET.fromstring(resp.text)
    assert root.findall("{http://www.w3.org/2005/Atom}entry") == []


async def test_public_cap_alert_xml_by_identifier_and_run_id(cap_client):
    client, _, _ = cap_client
    run = await _create_and_approve(client)
    for key in (run["cap_identifier"], run["id"]):
        resp = await client.get(f"/api/v1/cap/{key}.xml")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/cap+xml")
        assert resp.headers["x-cap-valid"] == "true"
        assert resp.text == run["cap_xml"]


async def test_public_cap_alert_404_for_pending_draft_and_unknown(cap_client):
    client, _, _ = cap_client
    created = await client.post(
        "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
    )
    run_id = created.json()["run"]["id"]
    assert (await client.get(f"/api/v1/cap/{run_id}.xml")).status_code == 404
    assert (await client.get("/api/v1/cap/nope.xml")).status_code == 404


async def test_public_cap_feed_alternate_link_points_to_web_dashboard(
    repo, settings, make_pipeline, make_app
):
    app, _, _ = await _client(
        repo, settings, make_pipeline, make_app, web_base_url="https://dash.example.test"
    )
    async with running_client(app) as client:
        await _create_and_approve(client)
        resp = await client.get("/api/v1/cap/feed.xml")
    assert resp.status_code == 200
    atom = "{http://www.w3.org/2005/Atom}"
    root = ET.fromstring(resp.text)
    alternate = [
        link.get("href")
        for link in root.findall(f"{atom}link")
        if link.get("rel") == "alternate" and link.get("type") == "text/html"
    ]
    assert alternate == ["https://dash.example.test"]


async def test_public_cap_alert_uses_indexed_lookup_past_100_runs(cap_client, repo, monkeypatch):
    client, _, _ = cap_client
    run = await _create_and_approve(client)
    # 120 newer published runs push the target out of any 100-row scan window.
    stored = await repo.get_agent_run(run["id"])
    for i in range(120):
        await repo.update_agent_run(
            stored.model_copy(
                update={"id": f"filler-{i}", "cap_identifier": f"filler-cap-{i}"}
            )
        )

    async def no_scan(*args, **kwargs):
        raise AssertionError("cap_alert must not scan list_agent_runs")

    lookups: list[str] = []
    original = repo.get_agent_run_by_cap_identifier

    async def spy(identifier):
        lookups.append(identifier)
        return await original(identifier)

    monkeypatch.setattr(repo, "list_agent_runs", no_scan)
    monkeypatch.setattr(repo, "get_agent_run_by_cap_identifier", spy)
    resp = await client.get(f"/api/v1/cap/{run['cap_identifier']}.xml")
    assert resp.status_code == 200
    assert resp.text == run["cap_xml"]
    assert lookups == [run["cap_identifier"]]


async def test_audio_followup_uses_targeted_audio_sent_stamp(cap_client, repo, monkeypatch):
    from mekong_shared.models import AgentRun

    import mekong_backend.routers.watch as watch_router

    client, telegram, _ = cap_client
    app = client._transport.app
    run = AgentRun.model_validate(await _create_and_approve(client)).model_copy(
        update={"audio_uri": None, "audio_url": "https://cdn.test/a.mp3", "audio_sent_at": None}
    )
    telegram.bot.audio.clear()
    stamps: list[tuple[str, object]] = []

    async def mark(run_id, sent_at):
        stamps.append((run_id, sent_at))

    async def no_full_update(*args, **kwargs):
        raise AssertionError("follow-up must not rewrite the whole run row")

    monkeypatch.setattr(repo, "mark_agent_run_audio_sent", mark)
    monkeypatch.setattr(repo, "update_agent_run", no_full_update)
    await watch_router._send_audio_followup(app, run)
    assert len(telegram.bot.audio) == 1
    assert len(stamps) == 1
    assert stamps[0][0] == run.id
    assert stamps[0][1] is not None


# --- T-Exercise: officer-only rehearsal channel -------------------------------------

DEMO_CHANNEL = "-1009999999999"
PUBLIC_CHANNEL = "-1001234567890"


async def test_exercise_target_never_resolves_public_channel(
    repo, settings, make_pipeline, make_app, monkeypatch, tmp_path
):
    from mekong_shared.audio_store import LocalAudioStore
    from mekong_shared.models import AudioRef

    import mekong_shared.watch as shared_watch

    app, telegram, pipeline = await _client(
        repo, settings, make_pipeline, make_app, telegram_demo_channel_id=DEMO_CHANNEL
    )
    pipeline.audio_store = LocalAudioStore(tmp_path / "voice", "http://testserver")
    await pipeline.audio_store.put("030502/test.mp3", b"ID3fake", "audio/mpeg")

    async def fake_probe(_pipeline, code, *, timeout=3.0):
        return AudioRef(uri="local:030502/test.mp3", url="http://testserver/audio/030502/test.mp3")

    monkeypatch.setattr(shared_watch, "cached_voice_note", fake_probe)
    async with running_client(app) as client:
        info = (await client.get("/api/v1/watch/channel-info")).json()
        assert info["exercise_channel_configured"] is True

        created = await client.post(
            "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
        )
        run_id = created.json()["run"]["id"]
        resp = await client.post(
            f"/api/v1/watch/runs/{run_id}/approve", json={"target": "exercise"}, headers=AUTH
        )
        assert resp.status_code == 200
        run = resp.json()["run"]

        # Text and voice note both land on the demo channel only, with visible EXERCISE banner.
        assert [chat for chat, _ in telegram.bot.sent] == [DEMO_CHANNEL]
        assert "EXERCISE / សមយុទ្ធ" in telegram.bot.sent[0][1]
        assert [a["chat_id"] for a in telegram.bot.audio] == [DEMO_CHANNEL]
        assert run["exercise"] is True
        assert run["cap_valid"] is True
        root = ET.fromstring(run["cap_xml"])
        assert root.findtext(f"{{{CAP_NAMESPACE}}}status") == "Exercise"

        chain = (await client.get("/api/v1/watch/audit-chain", headers=AUTH)).json()
        assert chain["valid"] is True, chain["errors"]
        assert chain["records"][-1]["exercise"] is True

        # Officers can still inspect the exercise CAP; the public feed never lists it.
        cap = await client.get(f"/api/v1/watch/runs/{run_id}/cap.xml", headers=AUTH)
        assert cap.status_code == 200
        feed = await client.get("/api/v1/cap/feed.xml")
        assert run["cap_identifier"] not in feed.text
        assert ET.fromstring(feed.text).findall("{http://www.w3.org/2005/Atom}entry") == []

        # A normal approval afterwards still goes public, has no EXERCISE banner, and is listed.
        public = await _create_and_approve(client)
        assert public["exercise"] is False
        assert telegram.bot.sent[-1][0] == PUBLIC_CHANNEL
        assert "EXERCISE / សមយុទ្ធ" not in telegram.bot.sent[-1][1]
        feed = await client.get("/api/v1/cap/feed.xml")
        # CAP identifiers are second-resolution, so count entries rather than match ids.
        assert len(ET.fromstring(feed.text).findall("{http://www.w3.org/2005/Atom}entry")) == 1
        assert public["cap_identifier"] in feed.text


async def test_exercise_target_rejects_same_channel_as_public(cap_client, repo):
    client, telegram, _ = cap_client
    state = client._transport.app.state
    state.settings = state.settings.model_copy(
        update={"telegram_demo_channel_id": state.settings.telegram_broadcast_channel_id}
    )
    created = await client.post(
        "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
    )
    run_id = created.json()["run"]["id"]
    resp = await client.post(
        f"/api/v1/watch/runs/{run_id}/approve", json={"target": "exercise"}, headers=AUTH
    )
    assert resp.status_code == 422
    assert resp.json()["title"] == "Exercise channel matches public channel"
    assert telegram.bot.sent == []
    assert (await repo.get_agent_run(run_id)).status.value == "pending_approval"


async def test_exercise_target_returns_503_when_unset(cap_client, repo):
    client, telegram, _ = cap_client
    assert (await client.get("/api/v1/watch/channel-info")).json()[
        "exercise_channel_configured"
    ] is False
    created = await client.post(
        "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
    )
    run_id = created.json()["run"]["id"]

    resp = await client.post(
        f"/api/v1/watch/runs/{run_id}/approve", json={"target": "exercise"}, headers=AUTH
    )
    assert resp.status_code == 503
    assert resp.json()["title"] == "Exercise channel is not configured"
    assert telegram.bot.sent == []
    assert telegram.bot.audio == []
    stored = await repo.get_agent_run(run_id)
    assert stored.status.value == "pending_approval"  # still approvable once configured


async def test_approve_rejects_unknown_target(cap_client):
    client, telegram, _ = cap_client
    created = await client.post(
        "/api/v1/watch/runs", json={"commune_code": "030502"}, headers=AUTH
    )
    run_id = created.json()["run"]["id"]
    resp = await client.post(
        f"/api/v1/watch/runs/{run_id}/approve", json={"target": "everyone"}, headers=AUTH
    )
    assert resp.status_code == 422
    assert telegram.bot.sent == []
