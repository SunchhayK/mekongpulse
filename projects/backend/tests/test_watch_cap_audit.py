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

    import mekong_backend.routers.watch as watch_router

    pipeline.audio_store = LocalAudioStore(tmp_path / "voice", "http://testserver")
    await pipeline.audio_store.put("030502/test.mp3", b"ID3fake", "audio/mpeg")

    async def fake_probe(_pipeline, code, *, timeout=3.0):
        return AudioRef(uri="local:030502/test.mp3", url="http://testserver/audio/030502/test.mp3")

    monkeypatch.setattr(watch_router, "cached_voice_note", fake_probe)
    run = await _create_and_approve(client)
    assert run["status"] == "published"
    assert len(telegram.bot.audio) == 1
    assert telegram.bot.audio[0]["audio"] == b"ID3fake"
    assert telegram.bot.audio[0]["chat_id"] == "-1001234567890"


async def test_audio_failure_never_fails_publish(cap_client, monkeypatch):
    client, telegram, _ = cap_client
    import mekong_backend.routers.watch as watch_router

    async def boom(*args, **kwargs):
        raise RuntimeError("tts cold")

    monkeypatch.setattr(watch_router, "cached_voice_note", boom)
    run = await _create_and_approve(client)
    assert run["status"] == "published"
    assert telegram.bot.audio == []
    assert telegram.bot.sent


async def test_channel_info_numeric_id_without_invite(cap_client):
    client, _, _ = cap_client
    resp = await client.get("/api/v1/watch/channel-info")
    assert resp.status_code == 200
    assert resp.json() == {"configured": True, "channel_label": None, "join_url": None}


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
