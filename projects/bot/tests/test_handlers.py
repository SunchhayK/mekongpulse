"""Telegram handler wiring with fake PTB objects (offline: no Bot API calls)."""

from __future__ import annotations

from types import SimpleNamespace

from telegram import BotCommandScopeChat, BotCommandScopeDefault, ReplyKeyboardMarkup

from mekong_bot.handlers import register_handlers
from mekong_bot.service import LOCATION_BUTTON, BotReply


class FakeMessage:
    def __init__(self, text: str) -> None:
        self.text = text
        self.edits: list[dict] = []

    async def edit_text(self, text, **kwargs):
        self.edits.append({"text": text, **kwargs})


class FakeChat:
    id = 42

    def __init__(self) -> None:
        self.sent: list[FakeMessage] = []
        self.sent_kwargs: list[dict] = []
        self.voices: list[dict] = []

    async def send_message(self, text, **kwargs):
        message = FakeMessage(text)
        self.sent.append(message)
        self.sent_kwargs.append(kwargs)
        return message

    async def send_voice(self, voice, **kwargs):
        self.voices.append({"voice": voice, **kwargs})

    async def send_action(self, action):
        return None


class FakeService:
    def __init__(self, reply: BotReply) -> None:
        self.reply = reply
        self.voice_kwargs: dict | None = None

    async def start(self, chat_id):
        return self.reply

    async def menu_button(self, chat_id, text):
        return None

    async def advisor(self, chat_id, text):
        return self.reply

    async def voice(self, chat_id, **kwargs):
        self.voice_kwargs = kwargs
        kwargs["download"]  # the handler hands over a lazy downloader
        return self.reply


class FakeApplication:
    def __init__(self) -> None:
        self.handlers = []

    def add_handler(self, handler):
        self.handlers.append(handler)


def _callback(service, name: str):
    app = FakeApplication()
    register_handlers(app, service)
    return next(h.callback for h in app.handlers if h.callback.__name__ == name)


def _update(chat: FakeChat, **message_fields):
    return SimpleNamespace(
        effective_chat=chat,
        effective_user=None,
        callback_query=None,
        message=SimpleNamespace(**message_fields),
    )


MARKDOWN_ANSWER = "### ផែនការ\n**Harvest now**\n* Move seed to high ground\nUse *dry* bags"


async def test_advisor_reply_is_rendered_as_telegram_html():
    chat = FakeChat()
    on_text = _callback(FakeService(BotReply(MARKDOWN_ANSWER)), "on_text")

    await on_text(_update(chat, text="Should I harvest?"), None)

    edit = chat.sent[0].edits[-1]
    assert edit["parse_mode"] == "HTML"
    assert "<b>Harvest now</b>" in edit["text"]
    assert "<b>ផែនការ</b>" in edit["text"]
    assert "• Move seed" in edit["text"]
    assert "*" not in edit["text"] and "#" not in edit["text"]


async def test_voice_note_gets_transcript_text_then_voice_answer():
    chat = FakeChat()
    service = FakeService(BotReply("🎙️ You asked: «x»\n\n**ok**", audio_bytes=b"mp3"))
    on_voice = _callback(service, "on_voice")
    voice = SimpleNamespace(duration=5, file_size=9000, mime_type="audio/ogg")

    await on_voice(_update(chat, voice=voice, audio=None), None)

    assert service.voice_kwargs["duration_seconds"] == 5
    assert service.voice_kwargs["file_size"] == 9000
    assert service.voice_kwargs["mime_type"] == "audio/ogg"
    edit = chat.sent[0].edits[-1]
    assert edit["parse_mode"] == "HTML" and "<b>ok</b>" in edit["text"]
    assert len(chat.voices) == 1


async def test_start_attaches_reply_keyboard_with_location_request():
    chat = FakeChat()
    start = _callback(
        FakeService(BotReply("សួស្តី", keyboard=[[LOCATION_BUTTON]])), "start"
    )

    await start(_update(chat, text="/start"), None)

    markup = chat.sent_kwargs[0]["reply_markup"]
    assert isinstance(markup, ReplyKeyboardMarkup)
    button = markup.keyboard[0][0]
    assert button.text == LOCATION_BUTTON
    assert button.request_location is True


class FakeBot:
    def __init__(self) -> None:
        self.calls: list[tuple[list, object]] = []

    async def set_my_commands(self, commands, scope=None):
        self.calls.append((commands, scope))


async def test_command_menu_hides_watch_from_farmers_but_shows_it_to_officers(settings):
    from mekong_bot.main import register_command_menu

    bot = FakeBot()
    await register_command_menu(bot, settings.model_copy(update={"officer_telegram_ids": "123, 456"}))

    default_commands, default_scope = bot.calls[0]
    assert isinstance(default_scope, BotCommandScopeDefault)
    names = [c.command for c in default_commands]
    assert "watch" not in names
    assert {"start", "risk", "report", "subscribe", "mysubs", "digest", "help"} <= set(names)
    assert all(any("ក" <= ch <= "៿" for ch in c.description[:3]) for c in default_commands)

    officer_scopes = {scope.chat_id: [c.command for c in cmds] for cmds, scope in bot.calls[1:]}
    assert set(officer_scopes) == {123, 456}
    assert all(isinstance(scope, BotCommandScopeChat) for _, scope in bot.calls[1:])
    assert all("watch" in names for names in officer_scopes.values())
