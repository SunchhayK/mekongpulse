"""Telegram dispatcher: subscriber fan-out, audio paths, failure isolation."""

from __future__ import annotations

from datetime import datetime, timezone

from mekong_shared.models import RiskTier, SentinelAlert, Subscription

from mekong_bot.dispatcher import DEFAULT_WEB_BASE_URL, make_telegram_dispatcher
from telegram import InputFile


class FakeBot:
    def __init__(self, raise_for: set[str] | None = None) -> None:
        self.messages: list[tuple[object, str]] = []
        self.voices: list[tuple[object, object, str | None]] = []
        self._raise_for = raise_for or set()

    async def send_message(self, chat_id, text, **kwargs) -> None:
        if str(chat_id) in self._raise_for:
            raise RuntimeError("chat blocked the bot")
        self.messages.append((chat_id, text))

    async def send_voice(self, chat_id, voice, caption=None, **kwargs) -> None:
        if str(chat_id) in self._raise_for:
            raise RuntimeError("chat blocked the bot")
        self.voices.append((chat_id, voice, caption))


def _alert(**overrides) -> SentinelAlert:
    base = dict(
        commune_id="030502",
        risk_tier=RiskTier.WARNING,
        directive_title="Emergency harvest acceleration",
        bulletin_text="សារព្រមានទឹកជំនន់ពី MekongPulse\n" + ("ព្រមាន! " * 700),
        dispatched_at=datetime.now(timezone.utc),
    )
    base.update(overrides)
    return SentinelAlert(**base)


def _subs() -> list[Subscription]:
    return [
        Subscription(telegram_chat_id="111", commune_id="030502"),
        Subscription(telegram_chat_id="222", commune_id="030502"),
    ]


async def test_dispatch_text_to_subscribers_and_channel(pipeline, settings):
    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": "-100999"})
    bot = FakeBot()
    dispatch = make_telegram_dispatcher(pipeline, bot)

    delivered = await dispatch(_alert(), _subs())

    assert delivered == 2
    chat_ids = [chat for chat, _ in bot.messages]
    assert chat_ids == [111, 222, -100999]  # subscribers int-coerced, then channel
    texts = [text for _, text in bot.messages]
    assert all(len(text) <= 4096 for text in texts)
    assert all("សារព្រមាន" in text for text in texts)


async def test_dispatch_uses_public_https_audio_url(pipeline):
    bot = FakeBot()
    dispatch = make_telegram_dispatcher(pipeline, bot)
    url = "https://storage.googleapis.com/bucket/030502/warning_1.mp3"

    delivered = await dispatch(
        _alert(audio_url=url, bulletin_text="🟠 **ប្រកាសព្រមានទឹកជំនន់ · ឃុំកំពង់ចាម**"),
        _subs()[:1],
    )

    assert delivered == 1
    assert bot.messages == []
    (chat_id, voice, caption) = bot.voices[0]
    assert chat_id == 111 and voice == url
    assert caption is not None and len(caption) <= 1024
    assert "<b>ប្រកាសព្រមានទឹកជំនន់ · ឃុំកំពង់ចាម</b>" in caption


async def test_dispatch_local_audio_reads_from_store(pipeline, settings):
    (settings.audio_dir / "030502").mkdir(parents=True, exist_ok=True)
    (settings.audio_dir / "030502" / "warning_1.mp3").write_bytes(b"MP3DATA")
    bot = FakeBot()
    dispatch = make_telegram_dispatcher(pipeline, bot)

    delivered = await dispatch(
        _alert(audio_url="http://localhost:8080/audio/030502/warning_1.mp3"), _subs()[:1]
    )

    assert delivered == 1
    voice = bot.voices[0][1]
    # Named .mp3 upload: raw bytes would reach Telegram as application.octet-stream.
    assert isinstance(voice, InputFile)
    assert voice.filename == "mekongpulse-030502.mp3"
    assert voice.input_file_content == b"MP3DATA"


async def test_dispatch_falls_back_to_text_when_audio_missing(pipeline):
    bot = FakeBot()
    dispatch = make_telegram_dispatcher(pipeline, bot)
    delivered = await dispatch(
        _alert(audio_url="http://localhost:8080/audio/030502/missing.mp3"), _subs()[:1]
    )
    assert delivered == 1
    assert bot.voices == []
    assert bot.messages[0][0] == 111


async def test_dispatch_isolates_subscriber_failures(pipeline, settings):
    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": None})
    bot = FakeBot(raise_for={"222"})
    dispatch = make_telegram_dispatcher(pipeline, bot)

    delivered = await dispatch(_alert(), _subs())

    assert delivered == 1  # 222 failed, 111 delivered, run survived
    assert [chat for chat, _ in bot.messages] == [111]


async def test_channel_post_appends_commune_link_but_dms_do_not(pipeline, settings):
    pipeline.settings = settings.model_copy(
        update={
            "telegram_broadcast_channel_id": "-100999",
            "web_base_url": "https://web.example",
        }
    )
    bot = FakeBot()
    dispatch = make_telegram_dispatcher(pipeline, bot)

    await dispatch(_alert(), _subs())

    channel_text = bot.messages[-1][1]
    assert bot.messages[-1][0] == -100999
    assert '<a href="https://web.example/km/commune?code=030502">' in channel_text
    assert channel_text.endswith("</a>")
    assert len(channel_text) <= 4096
    assert all("km/commune" not in text for _, text in bot.messages[:-1])


async def test_channel_link_uses_web_base_url_default(pipeline, settings):
    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": "-1"})
    bot = FakeBot()
    dispatch = make_telegram_dispatcher(pipeline, bot)

    await dispatch(_alert(), _subs()[:1])

    assert f'<a href="{DEFAULT_WEB_BASE_URL}/km/commune?code=030502">' in bot.messages[-1][1]
    assert bot.messages[-1][1].endswith("</a>")


async def test_dispatch_batched_fanout_delivers_all_with_failure_isolation(pipeline, settings):
    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": None})
    subs = [
        Subscription(telegram_chat_id=str(1000 + i), commune_id="030502") for i in range(30)
    ]
    bot = FakeBot(raise_for={"1005", "1020"})
    dispatch = make_telegram_dispatcher(
        pipeline, bot, batch_size=10, max_per_second=1000.0, concurrency=8
    )

    delivered = await dispatch(_alert(), subs, post_to_channel=False)

    assert delivered == 28
    assert len(bot.messages) == 28


async def test_dispatch_delegates_batches_to_cloud_tasks_when_configured(pipeline, settings):
    from mekong_shared.tasks import CloudTasksQueue

    created_tasks: list[dict] = []

    class FakeCloudTasksClient:
        def create_task(self, request):
            created_tasks.append(request)

    queue = CloudTasksQueue(
        project="demo-proj",
        location="asia-southeast1",
        watch_queue="mekongpulse-watch",
        dispatch_queue="mekongpulse-telegram-fanout",
        target_base_url="https://api.example",
        client=FakeCloudTasksClient(),
    )
    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": None})
    subs = [
        Subscription(telegram_chat_id=str(2000 + i), commune_id="030502") for i in range(30)
    ]
    bot = FakeBot()
    dispatch = make_telegram_dispatcher(pipeline, bot, task_queue=queue, batch_size=12)

    delivered = await dispatch(_alert(), subs, post_to_channel=False)

    assert delivered == 30
    assert len(created_tasks) == 3  # 12 + 12 + 6
    assert bot.messages == []  # delegated to Cloud Tasks, not sent inline


def _mock_patrol_pipeline(repo, settings, *, station_levels: dict[str, float], rates: dict[str, float] | None = None):
    """Build an offline Pipeline with mock MRC + Open-Meteo transports for bot patrol tests."""
    from datetime import timedelta

    import httpx
    from mekong_shared.mrc import MRCTelemetryClient
    from mekong_shared.pipeline import Pipeline
    from mekong_shared.stations import load_stations
    from mekong_shared.weather import OpenMeteoClient

    base_time = datetime(2026, 10, 16, 12, 0, 0, tzinfo=timezone.utc)
    stations = load_stations(str(settings.data_dir))
    handlers: dict[str, dict] = {}
    for sid, cfg in stations.items():
        level = station_levels.get(sid, round(cfg.alarm_stage_m - 2.5, 2))
        rate = (rates or {}).get(sid, 0.0)
        measurements = [
            {
                "d": (base_time - timedelta(minutes=15 * (4 - i))).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "w": round(level - rate * (4 - i) * 0.25, 3),
                "r": 0.0,
            }
            for i in range(5)
        ]
        handlers[sid] = {
            "station": {
                "stationId": sid,
                "name": cfg.name_en,
                "river": cfg.river,
                "latitude": cfg.lat,
                "longitude": cfg.lng,
                "alarmStage": cfg.alarm_stage_m,
                "floodStage": cfg.flood_stage_m,
                "waterLevel": measurements[-1]["w"],
                "lastMeasurement": measurements[-1]["d"],
            },
            "measurements": measurements,
        }

    async def mrc_handler(request: httpx.Request) -> httpx.Response:
        sid = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        entry = handlers.get(sid)
        return httpx.Response(200, json=entry) if entry else httpx.Response(404)

    weather_body = {
        "hourly": {
            "time": [(base_time + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(192)],
            "precipitation": [0.0] * 192,
            "soil_moisture_0_to_7cm": [0.30] * 192,
        }
    }

    async def weather_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=weather_body)

    return Pipeline(
        settings=settings.model_copy(update={"telegram_broadcast_channel_id": None}),
        repo=repo,
        mrc=MRCTelemetryClient(
            "https://mrc.test/api/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(mrc_handler)),
        ),
        weather=OpenMeteoClient(
            "https://weather.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(weather_handler)),
        ),
    )


async def test_multistage_cloud_tasks_enqueue_uses_real_run_id_and_distinct_dedup_keys(
    repo, settings
):
    """FR-06: RIPENING, TILLERING, and VEGETABLES batches get real run IDs & non-colliding keys."""
    import json

    from mekong_shared.sentinel import SentinelPatrol
    from mekong_shared.stations import load_stations
    from mekong_shared.tasks import CloudTasksQueue

    commune = "030502"
    station = "019802"
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("111", commune, "RIPENING", crop_type="RICE")
    await repo.upsert_subscription("222", commune, "TILLERING", crop_type="RICE")
    await repo.upsert_subscription("333", commune, None, crop_type="VEGETABLES")

    class AlreadyExists(Exception):
        pass

    created_tasks: list[dict] = []
    seen_names: set[str] = set()

    class StrictCloudTasksClient:
        def create_task(self, request):
            name = request["task"]["name"]
            if name in seen_names:
                raise AlreadyExists(f"ALREADY_EXISTS: {name}")
            seen_names.add(name)
            created_tasks.append(request)

    queue = CloudTasksQueue(
        project="demo-proj",
        location="asia-southeast1",
        watch_queue="mekongpulse-watch",
        dispatch_queue="mekongpulse-telegram-fanout",
        target_base_url="https://api.example",
        client=StrictCloudTasksClient(),
    )

    bot = FakeBot()
    p_calm = _mock_patrol_pipeline(repo, settings, station_levels={station: 12.5})
    await SentinelPatrol(
        p_calm, settings=p_calm.settings, dispatcher=make_telegram_dispatcher(p_calm, bot, task_queue=queue)
    ).run()
    created_tasks.clear()
    seen_names.clear()

    p_rise = _mock_patrol_pipeline(
        repo, settings, station_levels={station: 15.5}, rates={station: 0.02}
    )
    summary = await SentinelPatrol(
        p_rise, settings=p_rise.settings, dispatcher=make_telegram_dispatcher(p_rise, bot, task_queue=queue)
    ).run()

    commune_tasks = []
    for req in created_tasks:
        body = json.loads(req["task"]["http_request"]["body"].decode("utf-8"))
        if body["alert"]["commune_id"] == commune:
            commune_tasks.append((req["task"]["name"], body))

    assert len(commune_tasks) == 3
    dedup_keys = [body["dedup_key"] for _, body in commune_tasks]
    assert len(set(dedup_keys)) == 3
    for key in dedup_keys:
        assert "ad-hoc" not in key
        assert f"dispatch:{summary.run.id}:" in key
    assert any("RICE:RIPENING" in k for k in dedup_keys)
    assert any("RICE:TILLERING" in k for k in dedup_keys)
    assert any("VEGETABLES:" in k for k in dedup_keys)


async def test_sentinel_with_telegram_dispatcher_touches_notified_only_on_success(repo, settings):
    """FR-06: failed Telegram chat is NOT marked notified; succeeded chat IS."""
    from mekong_shared.sentinel import SentinelPatrol
    from mekong_shared.stations import load_stations

    commune = "030502"
    station = "019802"
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    await repo.upsert_subscription("111", commune, "RIPENING")
    await repo.upsert_subscription("222", commune, "RIPENING")

    bot = FakeBot(raise_for={"222"})
    p1 = _mock_patrol_pipeline(repo, settings, station_levels={station: 12.5})
    await SentinelPatrol(
        p1, settings=p1.settings, dispatcher=make_telegram_dispatcher(p1, bot)
    ).run()

    p2 = _mock_patrol_pipeline(
        repo, settings, station_levels={station: 15.5}, rates={station: 0.02}
    )
    summary = await SentinelPatrol(
        p2, settings=p2.settings, dispatcher=make_telegram_dispatcher(p2, bot)
    ).run()

    escalated = [a for a in summary.alerts if a.commune_id == commune]
    assert len(escalated) == 2  # public stage-unknown post + subscriber group
    assert escalated[1].recipients_count == 1
    assert repo.subscriptions[("111", commune)].last_notified_risk_tier is RiskTier.WARNING
    assert repo.subscriptions[("222", commune)].last_notified_risk_tier is None
    assert repo.subscriptions[("222", commune)].last_notified_at is None


async def test_dispatch_retries_telegram_retry_after_and_succeeds(pipeline, settings):
    """FR-06: Telegram 429 RetryAfter triggers bounded async retry and succeeds."""
    from datetime import timedelta

    from telegram.error import RetryAfter

    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": None})
    attempts: dict[int, int] = {}

    class FlakyRateLimitedBot:
        def __init__(self) -> None:
            self.messages: list[tuple[object, str]] = []

        async def send_message(self, chat_id, text, **kwargs) -> None:
            attempts[chat_id] = attempts.get(chat_id, 0) + 1
            if chat_id == 111 and attempts[chat_id] == 1:
                raise RetryAfter(0.01)
            if chat_id == 111 and attempts[chat_id] == 2:
                raise RetryAfter(timedelta(milliseconds=10))
            if chat_id == 222:
                raise RetryAfter(0.01)  # always rate-limited -> exhausts retries
            self.messages.append((chat_id, text))

    bot = FlakyRateLimitedBot()
    dispatch = make_telegram_dispatcher(pipeline, bot, max_per_second=1000.0)

    delivered = await dispatch(_alert(), _subs(), post_to_channel=False)

    assert delivered == 1
    assert [cid for cid, _ in bot.messages] == [111]
    assert attempts[111] == 3
    assert attempts[222] >= 2  # bounded retries attempted without hanging or aborting batch


async def test_dispatch_prunes_forbidden_chat_without_aborting_batch(pipeline, repo, settings):
    """FR-06: Telegram Forbidden unsubscribes the dead chat via repo without aborting batch."""
    from telegram.error import Forbidden

    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": None})
    await repo.upsert_subscription("111", "030502", "RIPENING")
    await repo.upsert_subscription("222", "030502", "RIPENING")
    await repo.upsert_subscription("333", "030502", "RIPENING")

    class ForbiddenBot:
        def __init__(self) -> None:
            self.messages: list[tuple[object, str]] = []

        async def send_message(self, chat_id, text, **kwargs) -> None:
            if chat_id == 222:
                raise Forbidden("Forbidden: bot was blocked by the user")
            self.messages.append((chat_id, text))

    bot = ForbiddenBot()
    subs = await repo.subscriptions_for_commune("030502")
    dispatch = make_telegram_dispatcher(pipeline, bot, max_per_second=1000.0)

    delivered = await dispatch(_alert(), subs, post_to_channel=False)

    assert delivered == 2
    assert {cid for cid, _ in bot.messages} == {111, 333}
    assert await repo.subscriptions_for_chat("222") == []
    assert len(await repo.subscriptions_for_chat("111")) == 1
    assert len(await repo.subscriptions_for_chat("333")) == 1


async def test_dispatch_long_markdown_bulletin_safe_html_and_bad_request_fallback(
    pipeline, settings
):
    """FR-06: >4,100-char Markdown formats with balanced HTML tags; BadRequest falls back to plain text."""
    from html.parser import HTMLParser

    from telegram.error import BadRequest

    class _TagBalanceChecker(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=False)
            self.stack: list[str] = []
            self.errors: list[str] = []

        def handle_starttag(self, tag, attrs):
            self.stack.append(tag)

        def handle_endtag(self, tag):
            if not self.stack or self.stack[-1] != tag:
                self.errors.append(f"mismatched </{tag}> (stack={self.stack})")
            else:
                self.stack.pop()

    # Craft a >4,150-char bulletin with Markdown bold & link right across the 4096-char boundary.
    long_bulletin = (
        "🟠 **ប្រកាសព្រមានទឹកជំនន់ · ឃុំកំពង់ចាម**\n"
        + ("• **ប្រមូលផលបន្ទាន់**៖ " + ("ក" * 180) + "\n") * 20
        + "🔗 **សូមចុចទីនេះ** [មើលផែនទីឃុំ និងស្តាប់សារសំឡេង](https://web.example/km/commune?code=030502&foo=1&bar=2)\n"
        + "**ចំណាំចុងក្រោយ**៖ តាមដានសារបន្ទាប់"
    )
    assert len(long_bulletin) > 4100

    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": "-100999"})
    bot = FakeBot()
    dispatch = make_telegram_dispatcher(pipeline, bot)

    delivered = await dispatch(
        _alert(bulletin_text=long_bulletin, english_bulletin="**Flood Warning** " + ("x" * 200)),
        _subs()[:1],
    )
    assert delivered == 1
    assert len(bot.messages) == 2  # subscriber + channel
    for _, text in bot.messages:
        assert len(text) <= 4096
        checker = _TagBalanceChecker()
        checker.feed(text)
        checker.close()
        assert checker.errors == [], f"HTML parse errors: {checker.errors}"
        assert checker.stack == [], f"Unclosed HTML tags: {checker.stack}"
        # Must not contain cut-off tag fragments like '<a href="...' at the end
        assert text.count("<") == text.count(">")

    # Now verify Telegram BadRequest ("Can't parse entities") triggers plain-text fallback
    class RejectHtmlBot:
        def __init__(self) -> None:
            self.sent: list[tuple[object, str, str | None]] = []

        async def send_message(self, chat_id, text, parse_mode=None, **kwargs) -> None:
            if parse_mode == "HTML":
                raise BadRequest("Can't parse entities: unsupported start tag at byte offset 42")
            self.sent.append((chat_id, text, parse_mode))

    fallback_bot = RejectHtmlBot()
    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": None})
    dispatch_fb = make_telegram_dispatcher(pipeline, fallback_bot)

    fb_delivered = await dispatch_fb(_alert(bulletin_text=long_bulletin), _subs()[:1])
    assert fb_delivered == 1
    assert len(fallback_bot.sent) == 1
    chat_id, plain_text, parse_mode = fallback_bot.sent[0]
    assert chat_id == 111
    assert parse_mode is None
    assert len(plain_text) <= 4096
    assert "<b>" not in plain_text
    assert "ប្រកាសព្រមានទឹកជំនន់" in plain_text


async def test_dispatch_voice_bad_request_and_retry_after_preserves_audio_bytes(pipeline, settings):
    """FR-06: voice send retries RetryAfter and falls back to plain-text caption with intact audio."""
    from telegram.error import BadRequest, RetryAfter

    (settings.audio_dir / "030502").mkdir(parents=True, exist_ok=True)
    (settings.audio_dir / "030502" / "v1.mp3").write_bytes(b"MP3BYTES")
    pipeline.settings = settings.model_copy(update={"telegram_broadcast_channel_id": None})

    class FlakyVoiceBot:
        def __init__(self) -> None:
            self.calls = 0
            self.delivered_voice: list[tuple[object, bytes, str | None, str | None]] = []

        async def send_voice(self, chat_id, voice, caption=None, parse_mode=None, **kwargs) -> None:
            self.calls += 1
            data = voice.input_file_content
            if self.calls == 1:
                raise RetryAfter(0.01)
            if parse_mode == "HTML":
                raise BadRequest("Can't parse entities: unclosed tag")
            self.delivered_voice.append((chat_id, data, caption, parse_mode))

    bot = FlakyVoiceBot()
    dispatch = make_telegram_dispatcher(pipeline, bot)
    delivered = await dispatch(
        _alert(
            audio_url="http://localhost:8080/audio/030502/v1.mp3",
            bulletin_text="🟠 **ប្រកាសព្រមាន · ឃុំកំពង់ចាម**",
        ),
        _subs()[:1],
        post_to_channel=False,
    )
    assert delivered == 1
    assert len(bot.delivered_voice) == 1
    cid, data, caption, parse_mode = bot.delivered_voice[0]
    assert cid == 111
    assert data == b"MP3BYTES"  # fresh BytesIO, not empty EOF after retry/fallback
    assert parse_mode is None
    assert caption is not None and "<b>" not in caption
