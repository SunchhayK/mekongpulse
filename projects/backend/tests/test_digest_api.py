"""Digest trigger: admin guard, unavailable path, channel post."""

from __future__ import annotations

from types import SimpleNamespace

from support import running_client


class FakeBot:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append((str(chat_id), text))
        return SimpleNamespace(message_id=11)


class FailingBot:
    async def send_message(self, chat_id, text, **kwargs):
        raise Exception("Bad Request: chat not found")


class FakeTelegramApp:
    def __init__(self, bot=None) -> None:
        self.bot = bot or FakeBot()

    async def shutdown(self) -> None:
        pass


async def test_digest_requires_admin_when_configured(repo, settings, make_pipeline, make_app):
    locked = settings.model_copy(update={"admin_token": "tok-123"})
    app = make_app(repository=repo, pipeline=make_pipeline(repo), settings_override=locked)
    async with running_client(app) as client:
        unauth = await client.post("/api/v1/digest/send")
        assert unauth.status_code == 401
        assert unauth.headers["content-type"].startswith("application/problem+json")

        response = await client.post(
            "/api/v1/digest/send", headers={"authorization": "Bearer tok-123"}
        )
        assert response.status_code == 200
        assert response.json()["status"] == "unavailable"  # Telegram not wired


async def test_digest_is_unavailable_without_telegram(client):
    response = await client.post("/api/v1/digest/send")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["digest_preview"]
    assert len(body["digest_preview"]) <= 200


async def test_digest_posts_to_channel_when_wired(repo, settings, make_pipeline, make_app):
    wired = settings.model_copy(update={"telegram_broadcast_channel_id": "chan-42"})
    telegram_app = FakeTelegramApp()
    app = make_app(
        repository=repo,
        pipeline=make_pipeline(repo),
        settings_override=wired,
        telegram_app=telegram_app,
    )
    async with running_client(app) as client:
        response = await client.post("/api/v1/digest/send")

    body = response.json()
    assert body["status"] == "posted"
    assert len(telegram_app.bot.messages) == 1
    chat_id, text = telegram_app.bot.messages[0]
    assert chat_id == "chan-42"
    assert "Mekong Pulse (មេគង្គភលស៍)" in text
    assert "━━━━━━━━━━━━━━━" in text
    assert "<b>របាយការណ៍ប្រចាំថ្ងៃស្ថានភាពទឹកជំនន់</b>" in text


async def test_digest_reports_actionable_publish_error(
    repo, settings, make_pipeline, make_app
):
    wired = settings.model_copy(update={"telegram_broadcast_channel_id": "chan-42"})
    app = make_app(
        repository=repo,
        pipeline=make_pipeline(repo),
        settings_override=wired,
        telegram_app=FakeTelegramApp(bot=FailingBot()),
    )
    async with running_client(app) as client:
        response = await client.post("/api/v1/digest/send")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "error"
    assert "administrator" in body["detail"]
    assert "TELEGRAM_BROADCAST_CHANNEL_ID" in body["detail"]
    assert body["digest_preview"]
    assert "chat not found" not in body["detail"].lower()


async def test_stage_advance_never_downgrades_ripening_and_skips_future_dates(
    repo, settings, make_pipeline, make_app
):
    """FR-02: /api/v1/digest/stage-advance reuses find_stage_advances() (no downgrades, no future dates)."""
    from datetime import date, timedelta

    telegram_app = FakeTelegramApp()
    app = make_app(
        repository=repo,
        pipeline=make_pipeline(repo),
        telegram_app=telegram_app,
    )
    today = date.today()
    # Farmer already on RIPENING with 40d planting date (VEGETATIVE) -> must NOT downgrade
    await repo.upsert_subscription(
        "6001", "030502", "RIPENING", crop_type="RICE", planting_date=today - timedelta(days=40)
    )
    # Future planting date (days < 0) with crop_stage=None -> must be skipped
    await repo.upsert_subscription(
        "6002", "030502", None, crop_type="RICE", planting_date=today + timedelta(days=10)
    )
    # Farmer on TILLERING with 45d planting date -> SHOULD advance to VEGETATIVE
    await repo.upsert_subscription(
        "6003", "030502", "TILLERING", crop_type="RICE", planting_date=today - timedelta(days=45)
    )

    async with running_client(app) as client:
        resp = await client.post("/api/v1/digest/stage-advance")
        assert resp.status_code == 200
        body = resp.json()
        assert body["checked"] == 3
        assert body["candidates"] == 1
        assert body["prompted"] == 1
        assert len(body["advancements"]) == 1
        assert body["advancements"][0]["chat_id"] == "6003"
        assert body["advancements"][0]["recommended_stage"] == "VEGETATIVE"
        assert [chat_id for chat_id, _ in telegram_app.bot.messages] == ["6003"]


async def test_assess_endpoint_propagates_crop_type(client, repo):
    """FR-02: POST /api/v1/communes/{code}/assess accepts and forwards crop_type."""
    from datetime import datetime, timezone
    from mekong_shared.models import StationSnapshot

    await repo.save_observation(
        StationSnapshot(
            station_id="019802",
            name="Kompong Cham",
            river="Mekong",
            level_m=15.5,
            alarm_stage_m=15.2,
            flood_stage_m=16.2,
            rate_of_rise_m_per_hr=0.0,
            recorded_at=datetime.now(timezone.utc),
        )
    )

    veg = await client.post(
        "/api/v1/communes/030502/assess",
        json={"crop_stage": "RIPENING", "crop_type": "VEGETABLES"},
    )
    assert veg.status_code == 200
    assert veg.json()["directive"] == "VEGETABLE_EARLY_HARVEST"

    live = await client.post(
        "/api/v1/communes/030502/assess",
        json={"crop_stage": "RIPENING", "crop_type": "LIVESTOCK"},
    )
    assert live.status_code == 200
    assert live.json()["directive"] == "LIVESTOCK_PREPARE_RELOCATION"
