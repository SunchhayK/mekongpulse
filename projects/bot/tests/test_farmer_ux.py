"""Farmer UX: voice questions, Khmer-first onboarding keyboard, menu buttons."""

from __future__ import annotations

import re

import pytest

from mekong_shared.adk_agent import ScriptedLLM, StepResult
from mekong_shared.models import CropStage
from mekong_shared.stt import TranscriptionUnavailable
from mekong_shared.tts import AudioArtifact, TTSUnavailable

import mekong_bot.service as service_module
from mekong_bot.service import (
    CROP_BUTTON,
    LOCATION_BUTTON,
    MAX_VOICE_SECONDS,
    VOICE_BUTTON,
    BotService,
)

from support import seed_warning_observations

COMMUNE = "030502"
SPEECH = b"\x4f\x67\x67\x53" + b"\x00" * 4000  # an OGG-ish clip above the minimum size
KHMER_ANSWER = "**ប្រមូលផលស្រូវឥឡូវនេះ**\n* ទឹកកំពុងឡើង។\nHarvest now: water is rising."


class FakeTTS:
    def __init__(self, *, fail: bool = False) -> None:
        self.spoken: list[str] = []
        self._fail = fail

    async def synthesize(self, text: str) -> AudioArtifact:
        self.spoken.append(text)
        if self._fail:
            raise TTSUnavailable("quota")
        return AudioArtifact(data=b"mp3-bytes", mime_type="audio/mpeg", duration_seconds=4.0)


def _voice_service(settings, pipeline, repo, answer_text: str = KHMER_ANSWER) -> BotService:
    pipeline.tts = FakeTTS()
    return BotService(settings, pipeline, repo, llm=ScriptedLLM([StepResult(text=answer_text)]))


def _stub_transcriber(monkeypatch, transcript: str = "តើខ្ញុំគួរច្រូតស្រូវទេ?") -> list[dict]:
    calls: list[dict] = []

    async def fake_transcribe(settings, audio, mime_type, locale_hint=None, *, state_store=None):
        calls.append({"audio": audio, "mime_type": mime_type})
        return transcript

    monkeypatch.setattr(service_module, "transcribe_audio", fake_transcribe)
    return calls


async def _download() -> bytes:
    return SPEECH


async def _voice(service: BotService, chat_id: str = "1", **overrides):
    kwargs = dict(download=_download, mime_type="audio/ogg", duration_seconds=4, file_size=len(SPEECH))
    kwargs.update(overrides)
    return await service.voice(chat_id, **kwargs)


# --- voice question -> transcript + advisor text + Khmer voice answer -----------


async def test_voice_question_echoes_transcript_and_answers_with_khmer_voice(
    settings, pipeline, repo, monkeypatch
):
    calls = _stub_transcriber(monkeypatch)
    service = _voice_service(settings, pipeline, repo)

    reply = await _voice(service)

    assert calls == [{"audio": SPEECH, "mime_type": "audio/ogg"}]
    assert reply.text.startswith("🎙️")
    assert "តើខ្ញុំគួរច្រូតស្រូវទេ?" in reply.text  # farmer can confirm what we heard
    assert "ប្រមូលផលស្រូវឥឡូវនេះ" in reply.text  # the advisor answer follows
    assert reply.audio_bytes == b"mp3-bytes"
    spoken = pipeline.tts.spoken[0]
    assert "ប្រមូលផលស្រូវឥឡូវនេះ" in spoken
    assert "Harvest" not in spoken and "*" not in spoken  # pure Khmer, no markdown
    turns = await repo.recent_turns("1")
    assert turns[0].content == "តើខ្ញុំគួរច្រូតស្រូវទេ?"  # same advisor path as typed text


async def test_voice_answer_audio_is_kept_short(settings, pipeline, repo, monkeypatch):
    _stub_transcriber(monkeypatch)
    long_answer = "\n".join(f"ចំណុចទី {i}៖ សូមរៀបចំបាវស្រូវ និងលើកកន្លែងទុកដាក់ឲ្យខ្ពស់។" for i in range(40))
    service = _voice_service(settings, pipeline, repo, long_answer)

    reply = await _voice(service)

    assert reply.audio_bytes == b"mp3-bytes"
    assert len(pipeline.tts.spoken[0]) <= service_module.MAX_SPOKEN_CHARS
    assert len(reply.text) > service_module.MAX_SPOKEN_CHARS  # full text still sent


async def test_english_answer_gets_text_only(settings, pipeline, repo, monkeypatch):
    _stub_transcriber(monkeypatch, "Should I harvest?")
    service = _voice_service(settings, pipeline, repo, "Harvest tonight; water is rising.")

    reply = await _voice(service)

    assert "Harvest tonight" in reply.text
    assert reply.audio_bytes is None
    assert pipeline.tts.spoken == []


async def test_tts_failure_still_sends_text(settings, pipeline, repo, monkeypatch):
    _stub_transcriber(monkeypatch)
    service = _voice_service(settings, pipeline, repo)
    pipeline.tts = FakeTTS(fail=True)

    reply = await _voice(service)

    assert "ប្រមូលផលស្រូវឥឡូវនេះ" in reply.text
    assert reply.audio_bytes is None


async def test_transcription_failure_asks_to_retry_or_type(settings, pipeline, repo, monkeypatch):
    async def failing(*args, **kwargs):
        raise TranscriptionUnavailable("empty transcript")

    monkeypatch.setattr(service_module, "transcribe_audio", failing)
    service = _voice_service(settings, pipeline, repo)

    reply = await _voice(service)

    assert reply.text == service_module.VOICE_NOT_HEARD
    assert "please try again or type" in reply.text.lower()
    assert reply.audio_bytes is None
    assert await repo.recent_turns("1") == []


async def test_download_failure_asks_to_retry(settings, pipeline, repo, monkeypatch):
    _stub_transcriber(monkeypatch)
    service = _voice_service(settings, pipeline, repo)

    async def broken_download() -> bytes:
        raise RuntimeError("telegram file api down")

    reply = await _voice(service, download=broken_download)

    assert reply.text == service_module.VOICE_NOT_HEARD


@pytest.mark.parametrize(
    "overrides",
    [
        {"duration_seconds": MAX_VOICE_SECONDS + 1},
        {"file_size": service_module.MAX_VOICE_BYTES + 1},
    ],
)
async def test_long_or_large_voice_rejected_before_download(
    settings, pipeline, repo, monkeypatch, overrides
):
    calls = _stub_transcriber(monkeypatch)
    service = _voice_service(settings, pipeline, repo)
    downloaded: list[bool] = []

    async def tracking_download() -> bytes:
        downloaded.append(True)
        return SPEECH

    reply = await _voice(service, download=tracking_download, **overrides)

    assert reply.text == service_module.VOICE_TOO_LONG
    assert downloaded == [] and calls == []


async def test_tiny_clip_is_treated_as_unheard(settings, pipeline, repo, monkeypatch):
    calls = _stub_transcriber(monkeypatch)
    service = _voice_service(settings, pipeline, repo)

    async def tiny() -> bytes:
        return b"\x00" * 200

    reply = await _voice(service, download=tiny, file_size=200)

    assert reply.text == service_module.VOICE_NOT_HEARD
    assert calls == []


async def test_voice_is_rate_limited_per_chat(settings, pipeline, repo, monkeypatch):
    calls = _stub_transcriber(monkeypatch)
    limited = settings.model_copy(update={"advisor_rate_limit_per_min": 1})
    service = _voice_service(limited, pipeline, repo)

    first = await _voice(service, "7")
    second = await _voice(service, "7")
    other_chat = await _voice(service, "8")

    assert first.audio_bytes == b"mp3-bytes"
    assert second.text == service_module.VOICE_RATE_LIMITED
    assert other_chat.text.startswith("🎙️ អ្នកបានសួរ")  # limit is per chat
    assert len(calls) == 2


# --- onboarding + menu buttons -------------------------------------------------


async def test_start_is_khmer_first_with_three_actions_and_location_keyboard(service):
    reply = await service.start("1")
    first_line = reply.text.splitlines()[0]
    assert any("ក" <= ch <= "៿" for ch in first_line)  # Khmer leads
    assert re.findall(r"/[a-z]+", reply.text) == ["/help"]  # no wall of slash commands
    assert "/help" in reply.text
    assert reply.keyboard == [[LOCATION_BUTTON], [VOICE_BUTTON, CROP_BUTTON]]
    assert reply.text.index("ផ្ញើទីតាំង") < reply.text.index("Send location")


async def test_help_keeps_the_command_list_without_officer_watch(service):
    reply = await service.help("1")
    for command in ("/risk", "/subscribe", "/mysubs", "/report", "/digest"):
        assert command in reply.text
    assert "/watch" not in reply.text


async def test_voice_button_explains_how_to_ask(service):
    reply = await service.menu_button("1", VOICE_BUTTON)
    assert reply is not None
    assert "🎤" in reply.text


async def test_crop_button_without_subscription_asks_for_location(service):
    reply = await service.menu_button("1", CROP_BUTTON)
    assert reply is not None
    assert "/subscribe" in reply.text
    assert reply.keyboard is not None and [LOCATION_BUTTON] in reply.keyboard


async def test_crop_button_with_one_subscription_offers_all_crops(service):
    await service.subscribe_stage("1", COMMUNE, "TILLERING")
    reply = await service.menu_button("1", CROP_BUTTON)
    assert reply is not None and reply.buttons is not None
    data = {button[1] for row in reply.buttons for button in row}
    assert {f"crop:{COMMUNE}:{stage.value}" for stage in CropStage} <= data
    assert f"croptype:{COMMUNE}:VEGETABLES" in data
    assert f"croptype:{COMMUNE}:LIVESTOCK" in data


async def test_crop_button_with_many_subscriptions_picks_commune_first(service):
    await service.subscribe_stage("1", COMMUNE, "TILLERING")
    await service.subscribe_stage("1", "081001", "RIPENING")
    reply = await service.menu_button("1", CROP_BUTTON)
    assert reply is not None and reply.buttons is not None
    assert {row[0][1] for row in reply.buttons} == {f"sub:{COMMUNE}", "sub:081001"}


async def test_free_text_is_not_a_menu_button(service):
    assert await service.menu_button("1", "Should I harvest?") is None


async def test_location_header_hides_the_resolution_method(service, repo):
    await seed_warning_observations(repo)
    reply = await service.location("1", 11.266, 105.033)
    header = reply.text.splitlines()[0]
    assert "ខ្ពប" in header
    assert "via" not in header and "polygon" not in header
