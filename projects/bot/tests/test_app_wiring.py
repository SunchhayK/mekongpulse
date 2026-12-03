"""Application wiring smoke tests (offline: no network, no polling)."""

from __future__ import annotations

from mekong_bot.app import build_application
from mekong_bot.service import BotService


def test_build_application_returns_none_without_token(settings, pipeline, repo):
    assert build_application(settings, pipeline=pipeline, repo=repo) is None


def test_build_application_registers_handlers_and_service(settings, pipeline, repo):
    with_token = settings.model_copy(update={"telegram_bot_token": "123456:TEST-TOKEN"})
    application = build_application(with_token, pipeline=pipeline, repo=repo)
    assert application is not None
    assert isinstance(application.bot_data["service"], BotService)
    assert application.bot_data["service"].audio_publisher is not None
    handlers = application.handlers[0]
    commands = {
        command
        for handler in handlers
        for command in getattr(handler, "commands", set())
    }
    assert {"start", "subscribe", "unsubscribe", "mysubs", "risk", "report", "digest"} <= commands


async def test_watch_audio_publisher_sends_named_mp3_with_title_and_performer(
    settings, pipeline, repo, monkeypatch
):
    from datetime import UTC, datetime

    from mekong_shared.models import AgentRun, RiskTier
    from telegram import InputFile

    configured = settings.model_copy(
        update={"telegram_bot_token": "123456:TEST-TOKEN", "telegram_broadcast_channel_id": "-100777"}
    )
    application = build_application(configured, pipeline=pipeline, repo=repo)
    sent: list[dict] = []

    async def fake_send_audio(self, chat_id, audio, **kwargs):
        sent.append({"chat_id": chat_id, "audio": audio, **kwargs})

    monkeypatch.setattr(type(application.bot), "send_audio", fake_send_audio)
    run = AgentRun(
        id="r1",
        commune_code="080404",
        commune_name_kh="កោះធំក",
        commune_name_en="Kaoh Thum Ka",
        current_tier=RiskTier.WARNING,
        draft_khmer="សារ",
        created_at=datetime.now(UTC),
    )
    publish_audio = application.bot_data["service"].audio_publisher

    assert await publish_audio(run, b"ID3bytes") is True
    assert await publish_audio(run, "https://cdn.test/a.mp3") is True

    upload, url = sent
    assert isinstance(upload["audio"], InputFile)
    assert upload["audio"].filename == "mekongpulse-080404.mp3"
    assert upload["audio"].input_file_content == b"ID3bytes"
    assert upload["title"] == "MekongPulse · កោះធំក"
    assert upload["performer"] == "MekongPulse (មេគង្គភលស៍)"
    assert url["audio"] == "https://cdn.test/a.mp3" and url["chat_id"] == "-100777"
