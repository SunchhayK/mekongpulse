"""python-telegram-bot wiring: a thin shell over BotService.

Every handler funnels into a BotService method and ships back a BotReply
(text, optional inline buttons, optional audio). No business logic here.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import suppress
from dataclasses import replace
from functools import wraps
from io import BytesIO

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from mekong_shared.bulletin import markdown_to_telegram_html

from .dispatcher import (
    CAPTION_LIMIT,
    MESSAGE_LIMIT,
    _markdown_to_plain_text,
    _render_safe_telegram_html,
    bilingual_voice_caption,
)
from .service import LOCATION_BUTTON, BotReply, BotService

log = logging.getLogger("mekongpulse.bot")

TECHNICAL_ERROR = (
    "⚠️ មានបញ្ហាបច្ចេកទេស — សូមព្យាយាមម្តងទៀត។\n"
    "Something went wrong on our side — please try again."
)

# LLM answers use Markdown the bulletin renderer does not cover: headings,
# "* " / "- " bullets and single-star emphasis would show as raw symbols.
_LLM_HEADING_RE = re.compile(r"^[ \t]*#{1,6}[ \t]+(.+?)[ \t#]*$", re.MULTILINE)
_LLM_BULLET_RE = re.compile(r"^([ \t]*)[*-][ \t]+", re.MULTILINE)
_LLM_EMPHASIS_RE = re.compile(r"(?<![*\w])\*(?![\s*])([^*\n]+?)(?<!\s)\*(?![*\w])")


def _tidy_llm_markdown(text: str) -> str:
    text = _LLM_HEADING_RE.sub(r"**\1**", text)
    text = _LLM_BULLET_RE.sub(r"\1• ", text)
    return _LLM_EMPHASIS_RE.sub(r"\1", text)


def _markup(reply: BotReply) -> InlineKeyboardMarkup | ReplyKeyboardMarkup | None:
    if reply.buttons:
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(label, callback_data=data) for label, data in row]
                for row in reply.buttons
            ]
        )
    if reply.keyboard:
        return ReplyKeyboardMarkup(
            [
                [
                    KeyboardButton(label, request_location=label == LOCATION_BUTTON)
                    for label in row
                ]
                for row in reply.keyboard
            ],
            resize_keyboard=True,
        )
    return None


async def _edit_placeholder(update: Update, placeholder, reply: BotReply) -> None:
    """Replace a "thinking…" placeholder with the reply as safe Telegram HTML."""
    text = _tidy_llm_markdown(reply.text)
    markup = _markup(replace(reply, keyboard=None))  # edits only take inline buttons
    try:
        await placeholder.edit_text(
            _render_safe_telegram_html(text, MESSAGE_LIMIT),
            reply_markup=markup,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        return
    except Exception:  # noqa: BLE001 - HTML rejected: retry once as plain text
        log.warning("placeholder HTML edit failed, retrying as plain text", exc_info=True)
    try:
        await placeholder.edit_text(
            _markdown_to_plain_text(text, MESSAGE_LIMIT), reply_markup=markup
        )
    except Exception:  # noqa: BLE001 - fall back to a fresh message
        log.warning("placeholder edit failed", exc_info=True)
        await _respond(update, replace(reply, audio_bytes=None))


async def _respond(update: Update, reply: BotReply) -> None:
    chat = update.effective_chat
    text = reply.text[:4096]
    html_text = markdown_to_telegram_html(text)
    query = update.callback_query
    if reply.edit and query is not None and query.message is not None:
        try:
            await query.edit_message_text(
                text=html_text[:4096],
                reply_markup=_markup(reply),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            return
        except Exception as exc:  # noqa: BLE001 - stale callback, fall back to a fresh message
            log.warning("message edit failed, sending a new message: %s", exc)
    if reply.audio_bytes:
        try:
            if len(html_text) <= 1024 and not reply.buttons:
                await chat.send_voice(
                    voice=InputFile(BytesIO(reply.audio_bytes), filename="bulletin.mp3"),
                    caption=html_text,
                    parse_mode="HTML",
                )
                return
            # Khmer + English headline so a non-Khmer reader knows what the clip says;
            # the full card follows as a text message.
            short_caption = _render_safe_telegram_html(bilingual_voice_caption(text), CAPTION_LIMIT)
            await chat.send_voice(
                voice=InputFile(BytesIO(reply.audio_bytes), filename="bulletin.mp3"),
                caption=short_caption,
                parse_mode="HTML",
            )
        except Exception as exc:  # noqa: BLE001 - fall back to text
            log.warning("voice send failed, falling back to text: %s", exc)
    try:
        await chat.send_message(
            text=html_text[:4096],
            reply_markup=_markup(reply),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    except Exception as exc:  # noqa: BLE001 - fall back to plain text on HTML parse error
        log.warning("HTML message send failed, falling back to plain text: %s", exc)
        await chat.send_message(text=text, reply_markup=_markup(reply))


def _safe(handler):
    """Handlers never crash the polling loop; users get a short apology."""

    @wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        typing_task: asyncio.Task | None = None
        if update.effective_chat is not None:
            typing_task = asyncio.create_task(_keep_typing(update.effective_chat))
        try:
            await handler(update, context)
        except Exception:  # noqa: BLE001
            log.exception("telegram handler failure")
            if update.effective_chat is not None:
                try:
                    await update.effective_chat.send_message(TECHNICAL_ERROR)
                except Exception:  # noqa: BLE001
                    pass
        finally:
            if typing_task is not None:
                typing_task.cancel()
                with suppress(asyncio.CancelledError):
                    await typing_task

    return wrapper


async def _keep_typing(chat) -> None:
    """Telegram's typing action lasts ~5s; keep it alive during long LLM/TTS calls."""
    while True:
        try:
            await chat.send_action(ChatAction.TYPING)
        except Exception:  # noqa: BLE001 - a failed action must not break the handler
            return
        await asyncio.sleep(4)


def register_handlers(application: Application, service: BotService) -> None:
    async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _respond(update, await service.start(update.effective_chat.id))

    async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _respond(update, await service.help(update.effective_chat.id))

    async def subscribe(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = " ".join(context.args or [])
        await _respond(update, await service.subscribe(update.effective_chat.id, query))

    async def unsubscribe(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = " ".join(context.args or [])
        await _respond(update, await service.unsubscribe(update.effective_chat.id, query))

    async def mysubs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _respond(update, await service.my_subscriptions(update.effective_chat.id))

    async def risk(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = " ".join(context.args or [])
        await _respond(update, await service.risk(update.effective_chat.id, query))

    async def report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _respond(update, await service.report(update.effective_chat.id))

    async def digest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await _respond(update, await service.digest(update.effective_chat.id))

    async def watch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = " ".join(context.args or [])
        if query:
            placeholder = await update.effective_chat.send_message(
                "⏳ កំពុងដំណើរការការឃ្លាំមើល…\nRunning the watch officer…"
            )
            reply = await service.watch(update.effective_chat.id, query)
            await _edit_placeholder(update, placeholder, reply)
            return
        await _respond(update, await service.watch(update.effective_chat.id, query))

    async def on_location(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        location = update.message.location
        await _respond(
            update, await service.location(update.effective_chat.id, location.latitude, location.longitude)
        )

    async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat = update.effective_chat
        menu = await service.menu_button(chat.id, update.message.text)
        if menu is not None:
            await _respond(update, menu)
            return
        placeholder = await chat.send_message("🤖 កំពុងគិត…\nThinking…")
        try:
            reply = await service.advisor(chat.id, update.message.text)
        except Exception:  # noqa: BLE001 - replace the placeholder, never leave it hanging
            log.exception("advisor handler failure")
            await placeholder.edit_text(TECHNICAL_ERROR)
            return
        await _edit_placeholder(update, placeholder, reply)

    async def on_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat = update.effective_chat
        media = update.message.voice or update.message.audio
        placeholder = await chat.send_message("🎧 កំពុងស្តាប់…\nListening…")

        async def download() -> bytes:
            telegram_file = await media.get_file()
            return bytes(await telegram_file.download_as_bytearray())

        try:
            reply = await service.voice(
                chat.id,
                download=download,
                mime_type=media.mime_type or "audio/ogg",
                duration_seconds=media.duration or 0,
                file_size=media.file_size,
            )
        except Exception:  # noqa: BLE001 - replace the placeholder, never leave it hanging
            log.exception("voice handler failure")
            await placeholder.edit_text(TECHNICAL_ERROR)
            return
        await _edit_placeholder(update, placeholder, reply)
        if reply.audio_bytes:
            try:
                await chat.send_voice(
                    voice=InputFile(BytesIO(reply.audio_bytes), filename="answer.mp3"),
                    caption="🔊 ចម្លើយជាសំឡេង / Voice answer",
                )
            except Exception:  # noqa: BLE001 - the text answer already went out
                log.warning("voice answer send failed", exc_info=True)

    async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()
        if query.data and (
            query.data.startswith("watch:pick:") or query.data.startswith("watch_pick:")
        ):
            try:
                await query.edit_message_text(
                    "⏳ កំពុងដំណើរការការឃ្លាំមើល…\nRunning the watch officer…"
                )
            except Exception:  # noqa: BLE001 - stale message; the service will respond anyway
                pass
        user = update.effective_user
        reporter = (user.first_name or user.username) if user else None
        await _respond(
            update,
            await service.callback(update.effective_chat.id, query.data, reporter=reporter),
        )

    application.add_handler(CommandHandler("start", _safe(start)))
    application.add_handler(CommandHandler("help", _safe(help_command)))
    application.add_handler(CommandHandler("subscribe", _safe(subscribe)))
    application.add_handler(CommandHandler("unsubscribe", _safe(unsubscribe)))
    application.add_handler(CommandHandler("mysubs", _safe(mysubs)))
    application.add_handler(CommandHandler("risk", _safe(risk)))
    application.add_handler(CommandHandler("report", _safe(report)))
    application.add_handler(CommandHandler("digest", _safe(digest)))
    application.add_handler(CommandHandler("watch", _safe(watch)))
    application.add_handler(MessageHandler(filters.LOCATION, _safe(on_location)))
    application.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, _safe(on_voice)))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _safe(on_text)))
    application.add_handler(CallbackQueryHandler(_safe(on_callback)))
