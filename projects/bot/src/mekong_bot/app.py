"""PTB Application builder shared by the webhook (backend) and polling (dev)."""

from __future__ import annotations

from mekong_shared.bulletin import markdown_to_telegram_html
from mekong_shared.config import Settings
from mekong_shared.models import AgentRun
from mekong_shared.pipeline import Pipeline
from mekong_shared.repository import Repository
from telegram.ext import Application

from .dispatcher import AUDIO_PERFORMER, audio_title, audio_upload
from .handlers import register_handlers
from .service import BotService


def build_application(
    settings: Settings, *, pipeline: Pipeline, repo: Repository
) -> Application | None:
    """Builds the bot application; None when no token is configured."""
    if not settings.telegram_bot_token:
        return None
    application = Application.builder().token(settings.telegram_bot_token).concurrent_updates(8).build()

    async def _publish(text: str) -> dict:
        channel = settings.telegram_broadcast_channel_id
        if not channel:
            return {"status": "unavailable"}
        try:
            message = await application.bot.send_message(
                chat_id=channel,
                text=markdown_to_telegram_html(text),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced as a value to the officer
            return {"status": "error", "detail": str(exc)[:200]}
        return {"message_id": getattr(message, "message_id", None)}

    async def _publish_audio(run: AgentRun, audio: bytes | str) -> bool:
        """Khmer voice note to the broadcast channel after an approved publish."""
        channel = settings.telegram_broadcast_channel_id
        if not channel:
            return False
        await application.bot.send_audio(
            chat_id=channel,
            audio=audio_upload(audio, run.commune_code),
            title=audio_title(run.commune_code, run.commune_name_kh, run.commune_name_en),
            performer=AUDIO_PERFORMER,
            caption="🔊 សេចក្តីជូនដំណឹងជាសំឡេង / Voice bulletin",
        )
        return True

    service = BotService(
        settings, pipeline, repo, publisher=_publish, audio_publisher=_publish_audio
    )
    register_handlers(application, service)
    application.bot_data["service"] = service
    return application
