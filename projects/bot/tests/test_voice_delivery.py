"""Khmer voice delivery: channel bulletin + audio helper and bilingual voice captions."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

from mekong_shared.bulletin import format_bilingual_broadcast
from mekong_shared.models import RiskTier, SentinelAlert
from telegram.error import BadRequest

from mekong_bot import dispatcher
from mekong_bot.dispatcher import (
    bilingual_voice_caption,
    make_telegram_dispatcher,
    send_channel_bulletin_with_voice,
)
from mekong_bot.handlers import register_handlers
from mekong_bot.service import BotReply


class ChannelBot:
    def __init__(self, *, reject_html: bool = False, audio_error: Exception | None = None) -> None:
        self.messages: list[dict] = []
        self.audios: list[dict] = []
        self.reject_html = reject_html
        self.audio_error = audio_error

    async def send_message(self, chat_id, text, parse_mode=None, **kwargs):
        if self.reject_html and parse_mode == "HTML":
            raise BadRequest("Can't parse entities: unclosed tag")
        self.messages.append({"chat_id": chat_id, "text": text, "parse_mode": parse_mode})
        return SimpleNamespace(message_id=100 + len(self.messages))

    async def send_audio(self, chat_id, audio, **kwargs):
        if self.audio_error is not None:
            raise self.audio_error
        payload = audio.input_file_content if hasattr(audio, "input_file_content") else audio
        self.audios.append({"chat_id": chat_id, "audio": payload, **kwargs})
        return SimpleNamespace(message_id=200 + len(self.audios))


async def test_channel_bulletin_sends_text_then_audio():
    bot = ChannelBot()

    result = await send_channel_bulletin_with_voice(
        bot,
        "-100999",
        "🟠 **ប្រកាសព្រមាន**",
        audio_bytes=b"MP3",
        voice_caption_markdown="**ព្រមាន**\nWarning",
    )

    assert result == {"message_id": 101, "audio_message_id": 201, "audio_sent": True}
    assert bot.messages[0]["chat_id"] == -100999
    assert bot.messages[0]["parse_mode"] == "HTML"
    assert "<b>ប្រកាសព្រមាន</b>" in bot.messages[0]["text"]
    audio = bot.audios[0]
    assert audio["chat_id"] == -100999
    assert audio["audio"] == b"MP3"
    assert audio["title"] == "MekongPulse Khmer Flood Alert"
    assert audio["caption"] == "<b>ព្រមាន</b>\nWarning"
    assert audio["parse_mode"] == "HTML"


async def test_channel_bulletin_falls_back_to_plain_text_on_html_rejection():
    bot = ChannelBot(reject_html=True)

    result = await send_channel_bulletin_with_voice(bot, "-1", "**Flood** warning", audio_bytes=b"MP3")

    assert bot.messages == [{"chat_id": -1, "text": "Flood warning", "parse_mode": None}]
    assert result["message_id"] == 101 and result["audio_sent"] is True
    assert bot.audios[0]["caption"] is None and bot.audios[0]["parse_mode"] is None


async def test_channel_bulletin_audio_failure_is_non_fatal():
    bot = ChannelBot(audio_error=RuntimeError("upload failed"))

    result = await send_channel_bulletin_with_voice(bot, "-1", "Flood", audio_bytes=b"MP3")

    assert result == {"message_id": 101, "audio_message_id": None, "audio_sent": False}
    assert len(bot.messages) == 1


async def test_channel_bulletin_audio_timeout_is_non_fatal(monkeypatch):
    class SlowAudioBot(ChannelBot):
        async def send_audio(self, chat_id, audio, **kwargs):
            await asyncio.sleep(5)

    monkeypatch.setattr(dispatcher, "AUDIO_SEND_TIMEOUT_SECONDS", 0.01)
    bot = SlowAudioBot()

    result = await send_channel_bulletin_with_voice(bot, "-1", "Flood", audio_bytes=b"MP3")

    assert result["audio_sent"] is False and result["message_id"] == 101


async def test_channel_bulletin_text_only_without_audio():
    bot = ChannelBot()

    result = await send_channel_bulletin_with_voice(bot, "-1", "Flood")

    assert result == {"message_id": 101, "audio_message_id": None, "audio_sent": False}
    assert bot.audios == []


def test_bilingual_caption_from_card_and_from_separate_parts():
    card = format_bilingual_broadcast(
        "🔴 **គ្រោះថ្នាក់ · ឃុំកំពង់ចាម**\n\nលម្អិត", "🔴 **Danger · Kampong Cham Commune**\n\nDetails"
    )

    assert bilingual_voice_caption(card) == (
        "🔴 **គ្រោះថ្នាក់ · ឃុំកំពង់ចាម**\n"
        "🔴 **Danger · Kampong Cham Commune**\n"
        "🔊 សារសំឡេងជាភាសាខ្មែរ / Khmer voice note"
    )
    assert bilingual_voice_caption("ព្រមាន\nលម្អិត", "Warning\nmore").splitlines()[:2] == [
        "ព្រមាន",
        "Warning",
    ]


async def test_channel_dispatch_pairs_cached_audio_with_bilingual_caption(pipeline, settings):
    (settings.audio_dir / "030502").mkdir(parents=True, exist_ok=True)
    (settings.audio_dir / "030502" / "v1.mp3").write_bytes(b"MP3BYTES")
    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": "-100999"})
    bot = ChannelBot()
    dispatch = make_telegram_dispatcher(pipeline, bot)
    alert = SentinelAlert(
        commune_id="030502",
        risk_tier=RiskTier.WARNING,
        directive_title="Harvest",
        bulletin_text="🟠 **ប្រកាសព្រមាន · ឃុំកំពង់ចាម**\nលម្អិត",
        english_bulletin="🟠 **Warning · Kampong Cham**\nDetails",
        audio_url="http://localhost:8080/audio/030502/v1.mp3",
        dispatched_at=datetime.now(UTC),
    )

    await dispatch(alert, [])

    assert [m["chat_id"] for m in bot.messages] == [-100999]
    assert len(bot.audios) == 1
    audio = bot.audios[0]
    assert audio["audio"] == b"MP3BYTES"
    assert audio["title"] == f"MekongPulse · {pipeline.gazetteer.get('030502').name_kh}"
    assert audio["performer"] == "MekongPulse (មេគង្គភលស៍)"
    assert "<b>ប្រកាសព្រមាន · ឃុំកំពង់ចាម</b>" in audio["caption"]
    assert "<b>Warning · Kampong Cham</b>" in audio["caption"]


async def test_location_reply_voice_caption_is_bilingual():
    class Chat:
        id = 42

        def __init__(self) -> None:
            self.voices: list[dict] = []
            self.sent: list[dict] = []

        async def send_voice(self, voice, **kwargs):
            self.voices.append(kwargs)

        async def send_message(self, text, **kwargs):
            self.sent.append({"text": text, **kwargs})

        async def send_action(self, action):
            return None

    card = format_bilingual_broadcast(
        "🟠 **ប្រកាសព្រមាន · ឃុំកំពង់ចាម**\n" + "ព្រមាន " * 200,
        "🟠 **Warning · Kampong Cham Commune**\n" + "warn " * 100,
    )

    class Service:
        async def location(self, chat_id, lat, lon):
            return BotReply(card, buttons=[[("Subscribe", "sub:030502")]], audio_bytes=b"MP3")

    class App:
        def __init__(self) -> None:
            self.handlers: list = []

        def add_handler(self, handler):
            self.handlers.append(handler)

    app = App()
    register_handlers(app, Service())
    on_location = next(h.callback for h in app.handlers if h.callback.__name__ == "on_location")
    chat = Chat()
    update = SimpleNamespace(
        effective_chat=chat,
        effective_user=None,
        callback_query=None,
        message=SimpleNamespace(location=SimpleNamespace(latitude=12.0, longitude=105.4)),
    )

    await on_location(update, None)

    assert len(chat.voices) == 1
    caption = chat.voices[0]["caption"]
    assert "<b>ប្រកាសព្រមាន · ឃុំកំពង់ចាម</b>" in caption
    assert "<b>Warning · Kampong Cham Commune</b>" in caption
    assert "Khmer voice note" in caption and len(caption) <= 1024
    assert len(chat.sent) == 1 and chat.sent[0]["reply_markup"] is not None  # full card follows
