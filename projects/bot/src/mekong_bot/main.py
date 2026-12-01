"""Dev/staging polling entrypoint: `uv run python -m mekong_bot.main`.

Production uses the webhook route in the backend instead; this process is for
local development where there is no public HTTPS endpoint.
"""

from __future__ import annotations

import asyncio
import logging

from telegram import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

from mekong_shared.config import Settings, get_settings
from mekong_shared.logging_utils import configure_logging, log_event
from mekong_shared.pipeline import Pipeline
from mekong_shared.repository import create_audio_store, create_repository

from .app import build_application
from .service import officer_ids

log = logging.getLogger("mekongpulse.bot")

FARMER_COMMANDS = [
    BotCommand("start", "ចាប់ផ្តើម / Start"),
    BotCommand("risk", "ហានិភ័យ និងដំបូន្មាន / Risk + advice"),
    BotCommand("report", "រាយការណ៍ទឹក / Report water"),
    BotCommand("subscribe", "តាមដានឃុំ / Follow a commune"),
    BotCommand("mysubs", "ឃុំដែលអ្នកតាមដាន / Your communes"),
    BotCommand("digest", "របាយការណ៍ប្រចាំថ្ងៃ / Daily digest"),
    BotCommand("help", "ជំនួយ / Help"),
]
OFFICER_COMMANDS = [
    *FARMER_COMMANDS,
    BotCommand("watch", "🛡 ឃ្លាំមើល / Watch officer draft"),
]


async def register_command_menu(bot, settings: Settings) -> None:
    """Farmers see the public menu; /watch shows only in allowlisted officer chats."""
    await bot.set_my_commands(FARMER_COMMANDS, scope=BotCommandScopeDefault())
    for officer_id in sorted(officer_ids(settings)):
        try:
            await bot.set_my_commands(OFFICER_COMMANDS, scope=BotCommandScopeChat(officer_id))
        except Exception as exc:  # noqa: BLE001 - e.g. officer never opened the bot
            log.warning("could not set the officer menu for %s: %s", officer_id, exc)


async def run_polling() -> None:
    settings = get_settings()
    logger = configure_logging("mekong-bot")
    repo = create_repository(settings)
    await repo.init()
    pipeline = Pipeline(settings=settings, repo=repo, audio_store=create_audio_store(settings))
    await pipeline.ensure_seeded()

    application = build_application(settings, pipeline=pipeline, repo=repo)
    if application is None:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set; cannot start polling.")

    await application.initialize()
    try:
        await register_command_menu(application.bot, settings)
        log_event(logger, "BOT_COMMANDS_REGISTERED", count=len(FARMER_COMMANDS))
    except Exception as exc:  # noqa: BLE001 - the menu must never block polling
        log.warning("could not register the command menu: %s", exc)
    await application.start()
    assert application.updater is not None
    await application.updater.start_polling(drop_pending_updates=True)
    log_event(logger, "BOT_POLLING_STARTED", environment=settings.environment)
    try:
        await asyncio.Event().wait()
    finally:
        await application.updater.stop()
        await application.stop()
        await application.shutdown()
        await repo.close()
        log_event(logger, "BOT_POLLING_STOPPED")


def main() -> None:
    try:
        asyncio.run(run_polling())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
