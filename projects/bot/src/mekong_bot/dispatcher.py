"""Sentinel -> Telegram dispatch: batched, rate-limited subscriber fan-out + channel post."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import timedelta
from io import BytesIO
from typing import Awaitable, Callable, Sequence, TypeVar

from mekong_shared.bulletin import (
    BILINGUAL_SEPARATOR,
    DEFAULT_WEB_BASE_URL,
    commune_deeplink,
    format_bilingual_broadcast,
    markdown_to_telegram_html,
)
from mekong_shared.models import SentinelAlert, Subscription
from mekong_shared.pipeline import Pipeline
from mekong_shared.sentinel import DispatchResult
from mekong_shared.tasks import CloudTasksQueue, TaskQueue
from telegram import InputFile
from telegram.error import BadRequest, Forbidden, RetryAfter

log = logging.getLogger("mekongpulse.bot")

CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096
DEFAULT_BATCH_SIZE = 25
DEFAULT_MAX_PER_SECOND = 25.0  # stay safely under Telegram's 30 msg/sec cap
DEFAULT_CONCURRENCY = 8
DEFAULT_MAX_RETRIES = 3
DEFAULT_MAX_RETRY_DELAY_SECONDS = 30.0
AUDIO_SEND_TIMEOUT_SECONDS = 20.0  # audio is a bonus; never hold the bulletin hostage
AUDIO_TITLE = "MekongPulse Khmer Flood Alert"
AUDIO_PERFORMER = "MekongPulse (មេគង្គភលស៍)"

_T = TypeVar("_T")

_HTML_TOKEN_RE = re.compile(
    r"<(?P<close>/)?(?P<tag>b|i|a)(?:\s+[^>]*)?>|&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);|.",
    re.DOTALL,
)
_PLAIN_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_PLAIN_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_PLAIN_ITALIC_RE = re.compile(r"(^|[\s(>])_([^_\n]+)_(?=$|[\s).,!?:;<])", re.MULTILINE)


def audio_upload(audio: bytes | str, commune_code: str) -> InputFile | str:
    """Named .mp3 upload so Telegram shows an audio player, not application.octet-stream.

    Raw bytes without a filename reach Telegram as an untyped document; https
    URLs pass through unchanged.
    """
    if isinstance(audio, str):
        return audio
    return InputFile(BytesIO(audio), filename=f"mekongpulse-{commune_code}.mp3")


def audio_title(commune_code: str, name_kh: str | None = None, name_en: str | None = None) -> str:
    return f"MekongPulse · {name_kh or name_en or commune_code}"


def _chat_id(value: str | int):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _render_safe_telegram_html(markdown_text: str, limit: int) -> str:
    """Convert Markdown to Telegram HTML and truncate without breaking tags or entities."""
    if not markdown_text or limit <= 0:
        return ""
    rendered = markdown_to_telegram_html(markdown_text)
    if len(rendered) <= limit:
        return rendered

    ellipsis = "…" if limit >= 1 else ""
    out: list[str] = []
    out_len = 0
    stack: list[str] = []

    for match in _HTML_TOKEN_RE.finditer(rendered):
        token = match.group(0)
        tag = match.group("tag")
        is_close = bool(match.group("close"))

        if tag and not is_close:
            # Reserve space for the open tag, at least 1 char of content, ellipsis, and all closers.
            future_closing_len = sum(len(t) + 3 for t in stack) + len(tag) + 3
            if out_len + len(token) + 1 + len(ellipsis) + future_closing_len > limit:
                break
            out.append(token)
            out_len += len(token)
            stack.append(tag)
        elif tag and is_close:
            out.append(token)
            out_len += len(token)
            if stack and stack[-1] == tag:
                stack.pop()
        else:
            closing_len = sum(len(t) + 3 for t in stack)
            if out_len + len(token) + len(ellipsis) + closing_len > limit:
                break
            out.append(token)
            out_len += len(token)

    # Drop any trailing open tag that ended up with no body (e.g. next token was a multi-char entity).
    while out and stack and out[-1].startswith("<") and not out[-1].startswith("</"):
        removed = out.pop()
        out_len -= len(removed)
        stack.pop()

    closing_len = sum(len(t) + 3 for t in stack)
    if ellipsis and out_len + len(ellipsis) + closing_len <= limit:
        out.append(ellipsis)
    for tag in reversed(stack):
        out.append(f"</{tag}>")
    return "".join(out)


def _markdown_to_plain_text(markdown_text: str, limit: int) -> str:
    """Strip Markdown into clean plain text bounded to `limit` for Telegram fallback sends."""
    if not markdown_text or limit <= 0:
        return ""
    plain = _PLAIN_LINK_RE.sub(r"\1 (\2)", markdown_text)
    plain = _PLAIN_BOLD_RE.sub(r"\1", plain)
    plain = _PLAIN_ITALIC_RE.sub(r"\1\2", plain)
    if len(plain) <= limit:
        return plain
    if limit == 1:
        return plain[:1]
    return plain[: limit - 1] + "…"


def _retry_delay_seconds(exc: RetryAfter, max_retry_delay: float) -> float:
    raw = exc.retry_after
    seconds = raw.total_seconds() if isinstance(raw, timedelta) else float(raw)
    return min(max(0.0, seconds), max_retry_delay)


def _is_html_parse_error(exc: BadRequest) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "can't parse entities",
            "parse entities",
            "unsupported start tag",
            "unclosed",
            "entity",
        )
    )


async def _call_with_retry(
    factory: Callable[[], Awaitable[_T]],
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    max_retry_delay: float = DEFAULT_MAX_RETRY_DELAY_SECONDS,
) -> _T:
    """Invoke a Telegram Bot API call with bounded async retry on 429 RetryAfter."""
    attempt = 0
    while True:
        try:
            return await factory()
        except RetryAfter as exc:
            if attempt >= max_retries:
                raise
            attempt += 1
            delay = _retry_delay_seconds(exc, max_retry_delay)
            log.warning(
                "Telegram 429 RetryAfter (%.2fs); retrying attempt %d/%d",
                delay,
                attempt,
                max_retries,
            )
            if delay > 0:
                await asyncio.sleep(delay)


async def _send_message_safe(
    bot,
    resolved_chat,
    html_text: str,
    plain_text: str,
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    max_retry_delay: float = DEFAULT_MAX_RETRY_DELAY_SECONDS,
):
    """Send HTML message with bounded RetryAfter retry and plain-text fallback on BadRequest."""
    try:
        return await _call_with_retry(
            lambda: bot.send_message(
                chat_id=resolved_chat,
                text=html_text,
                parse_mode="HTML",
                disable_web_page_preview=True,
            ),
            max_retries=max_retries,
            max_retry_delay=max_retry_delay,
        )
    except BadRequest as exc:
        if not _is_html_parse_error(exc):
            raise
        log.warning(
            "Telegram HTML parse failed for chat %s (%s); falling back to plain text",
            resolved_chat,
            exc,
        )
        return await _call_with_retry(
            lambda: bot.send_message(
                chat_id=resolved_chat,
                text=plain_text,
                disable_web_page_preview=True,
            ),
            max_retries=max_retries,
            max_retry_delay=max_retry_delay,
        )


async def _send_voice_safe(
    bot,
    resolved_chat,
    voice_factory: Callable[[], object],
    html_caption: str,
    plain_caption: str,
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    max_retry_delay: float = DEFAULT_MAX_RETRY_DELAY_SECONDS,
) -> None:
    """Send voice note with bounded RetryAfter retry and plain-text caption fallback."""
    try:
        await _call_with_retry(
            lambda: bot.send_voice(
                chat_id=resolved_chat,
                voice=voice_factory(),
                caption=html_caption,
                parse_mode="HTML",
            ),
            max_retries=max_retries,
            max_retry_delay=max_retry_delay,
        )
    except BadRequest as exc:
        if not _is_html_parse_error(exc):
            raise
        log.warning(
            "Telegram voice HTML caption parse failed for chat %s (%s); falling back to plain text",
            resolved_chat,
            exc,
        )
        await _call_with_retry(
            lambda: bot.send_voice(
                chat_id=resolved_chat,
                voice=voice_factory(),
                caption=plain_caption,
            ),
            max_retries=max_retries,
            max_retry_delay=max_retry_delay,
        )


async def _audio_bytes(pipeline: Pipeline, url: str) -> bytes | None:
    """Fetch local-store audio so dev/staging works without a public URL."""
    marker = "/audio/"
    index = url.find(marker)
    if index < 0 or pipeline.audio_store is None:
        return None
    key = url[index + len(marker) :].split("?", 1)[0]
    try:
        return await pipeline.audio_store.get(f"local:{key}")
    except Exception:  # noqa: BLE001 - audio is best-effort, text always goes out
        return None


def bilingual_voice_caption(khmer: str, english: str | None = None) -> str:
    """Concise Markdown caption for a Khmer voice note: Khmer headline + English headline.

    `khmer` may be a full bilingual card (Khmer, separator, English); the English
    headline is then taken from below the separator.
    """
    kh_part, sep, en_part = (khmer or "").partition(BILINGUAL_SEPARATOR)
    if not sep:
        en_part = english or ""

    def _headline(text: str) -> str:
        return next((line.strip() for line in text.splitlines() if line.strip()), "")

    lines = [line for line in (_headline(kh_part), _headline(en_part)) if line]
    lines.append("🔊 សារសំឡេងជាភាសាខ្មែរ / Khmer voice note")
    return "\n".join(lines)


async def _send_audio_nonfatal(
    bot,
    resolved_chat,
    audio: bytes | str,
    *,
    filename: str,
    caption_markdown: str | None,
    title: str = AUDIO_TITLE,
):
    """Send a Khmer audio clip (bytes or https URL); return the message or None on any failure."""
    caption = _render_safe_telegram_html(caption_markdown, CAPTION_LIMIT) if caption_markdown else None

    def _payload():  # fresh stream per attempt so a retry never sends an empty file
        return InputFile(BytesIO(audio), filename=filename) if isinstance(audio, bytes) else audio

    try:
        return await asyncio.wait_for(
            _call_with_retry(
                lambda: bot.send_audio(
                    chat_id=resolved_chat,
                    audio=_payload(),
                    title=title,
                    performer=AUDIO_PERFORMER,
                    caption=caption,
                    parse_mode="HTML" if caption else None,
                ),
                max_retries=1,
            ),
            timeout=AUDIO_SEND_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - the text bulletin already went out
        log.warning("Khmer audio send to %s failed (%s); text-only delivery", resolved_chat, exc)
        return None


async def send_channel_bulletin_with_voice(
    bot,
    channel_id: str | int,
    text_markdown: str,
    *,
    audio_bytes: bytes | None = None,
    audio_filename: str = "mekongpulse-khmer.mp3",
    voice_caption_markdown: str | None = None,
) -> dict:
    """Post an HTML bulletin (plain-text fallback), then the pre-warmed Khmer audio.

    The text always goes first and its failure propagates; the audio is best-effort
    and bounded by a timeout, so a slow or rejected upload never blocks the bulletin.
    """
    resolved_chat = _chat_id(channel_id)
    message = await _send_message_safe(
        bot,
        resolved_chat,
        _render_safe_telegram_html(text_markdown, MESSAGE_LIMIT),
        _markdown_to_plain_text(text_markdown, MESSAGE_LIMIT),
    )
    audio_message = None
    if audio_bytes:
        audio_message = await _send_audio_nonfatal(
            bot,
            resolved_chat,
            audio_bytes,
            filename=audio_filename,
            caption_markdown=voice_caption_markdown,
        )
    return {
        "message_id": getattr(message, "message_id", None),
        "audio_message_id": getattr(audio_message, "message_id", None),
        "audio_sent": audio_message is not None,
    }


class _TokenBucket:
    """Simple async rate limiter capping dispatches to <= `rate` per second."""

    def __init__(self, rate: float) -> None:
        self._rate = max(1.0, float(rate))
        self._interval = 1.0 / self._rate
        self._lock = asyncio.Lock()
        self._next_slot = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if self._next_slot <= now:
                self._next_slot = now + self._interval
                return
            wait = self._next_slot - now
            self._next_slot += self._interval
        if wait > 0:
            await asyncio.sleep(wait)


async def send_alert_to_chat(
    pipeline: Pipeline,
    bot,
    chat_id: str | int,
    alert: SentinelAlert,
    *,
    cached_audio: bytes | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    max_retry_delay: float = DEFAULT_MAX_RETRY_DELAY_SECONDS,
) -> None:
    """Deliver a single alert (voice note if available, otherwise HTML message) to one chat."""
    html_text = _render_safe_telegram_html(alert.bulletin_text, MESSAGE_LIMIT)
    plain_text = _markdown_to_plain_text(alert.bulletin_text, MESSAGE_LIMIT)
    resolved_chat = _chat_id(chat_id)

    async def _send_voice_with_text(voice_factory: Callable[[], object]) -> None:
        if len(html_text) <= CAPTION_LIMIT:
            await _send_voice_safe(
                bot,
                resolved_chat,
                voice_factory,
                html_text,
                _markdown_to_plain_text(alert.bulletin_text, CAPTION_LIMIT),
                max_retries=max_retries,
                max_retry_delay=max_retry_delay,
            )
            return
        first_line = (alert.bulletin_text.splitlines() or [""])[0]
        short_html = _render_safe_telegram_html(first_line, CAPTION_LIMIT)
        short_plain = _markdown_to_plain_text(first_line, CAPTION_LIMIT)
        await _send_voice_safe(
            bot,
            resolved_chat,
            voice_factory,
            short_html,
            short_plain,
            max_retries=max_retries,
            max_retry_delay=max_retry_delay,
        )
        await _send_message_safe(
            bot,
            resolved_chat,
            html_text,
            plain_text,
            max_retries=max_retries,
            max_retry_delay=max_retry_delay,
        )

    if alert.audio_url:
        if alert.audio_url.startswith("https://"):
            url = alert.audio_url
            await _send_voice_with_text(lambda: url)
            return
        data = cached_audio if cached_audio is not None else await _audio_bytes(pipeline, alert.audio_url)
        if data:
            filename = f"mekongpulse-{alert.commune_id}.mp3"
            await _send_voice_with_text(lambda: InputFile(BytesIO(data), filename=filename))
            return
    await _send_message_safe(
        bot,
        resolved_chat,
        html_text,
        plain_text,
        max_retries=max_retries,
        max_retry_delay=max_retry_delay,
    )


async def _prune_dead_chat(pipeline: Pipeline, chat_id: str, commune_id: str) -> None:
    """Unsubscribe a chat that blocked/deactivated the bot without breaking the batch."""
    try:
        await pipeline.repo.remove_subscription(chat_id, commune_id)
        if hasattr(pipeline.repo, "subscriptions_for_chat"):
            for remaining in await pipeline.repo.subscriptions_for_chat(chat_id):
                await pipeline.repo.remove_subscription(chat_id, remaining.commune_id)
    except Exception as exc:  # noqa: BLE001 - pruning must never abort the batch
        log.warning("failed to prune forbidden chat %s: %s", chat_id, exc)


async def dispatch_alert_batch(
    pipeline: Pipeline,
    bot,
    alert: SentinelAlert,
    chat_ids: Sequence[str | int],
    *,
    max_per_second: float = DEFAULT_MAX_PER_SECOND,
    concurrency: int = DEFAULT_CONCURRENCY,
    max_retries: int = DEFAULT_MAX_RETRIES,
    max_retry_delay: float = DEFAULT_MAX_RETRY_DELAY_SECONDS,
) -> DispatchResult:
    """Deliver one batch of alerts with bounded concurrency, <=25 msg/sec rate limit,
    bounded RetryAfter retry, and Forbidden subscription pruning."""
    if not chat_ids:
        return DispatchResult()

    cached_audio: bytes | None = None
    if alert.audio_url and not alert.audio_url.startswith("https://"):
        cached_audio = await _audio_bytes(pipeline, alert.audio_url)

    bucket = _TokenBucket(max_per_second)
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def _deliver_one(raw_chat_id: str | int) -> tuple[str, str]:
        chat_str = str(raw_chat_id)
        async with semaphore:
            await bucket.acquire()
            try:
                await send_alert_to_chat(
                    pipeline,
                    bot,
                    raw_chat_id,
                    alert,
                    cached_audio=cached_audio,
                    max_retries=max_retries,
                    max_retry_delay=max_retry_delay,
                )
                return (chat_str, "delivered")
            except Forbidden as exc:
                log.warning("chat %s blocked/deactivated bot (%s); pruning subscription", chat_str, exc)
                await _prune_dead_chat(pipeline, chat_str, alert.commune_id)
                return (chat_str, "pruned")
            except Exception as exc:  # noqa: BLE001 - one bad chat must not stop the batch
                log.warning("alert delivery failed for chat %s: %s", raw_chat_id, exc)
                return (chat_str, "failed")

    outcomes = await asyncio.gather(*(_deliver_one(cid) for cid in chat_ids))
    delivered_ids = [cid for cid, status in outcomes if status == "delivered"]
    pruned_ids = [cid for cid, status in outcomes if status == "pruned"]
    failed_ids = [cid for cid, status in outcomes if status != "delivered"]
    return DispatchResult(
        delivered_ids,
        failed_chat_ids=failed_ids,
        pruned_chat_ids=pruned_ids,
    )


def make_telegram_dispatcher(
    pipeline: Pipeline,
    bot,
    *,
    task_queue: TaskQueue | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_per_second: float = DEFAULT_MAX_PER_SECOND,
    concurrency: int = DEFAULT_CONCURRENCY,
    max_retries: int = DEFAULT_MAX_RETRIES,
    max_retry_delay: float = DEFAULT_MAX_RETRY_DELAY_SECONDS,
):
    """Returns the Sentinel dispatcher callable bound to a PTB Bot.

    When `task_queue` is a `CloudTasksQueue`, subscriber batches are enqueued onto
    Cloud Tasks for durable, rate-limited fan-out. Otherwise, batches are dispatched
    in-process with bounded async concurrency capped at `<= 25 msg/sec`.
    """
    settings = pipeline.settings
    chunk_size = max(1, batch_size)

    async def dispatch(
        alert: SentinelAlert,
        subscribers: list[Subscription],
        post_to_channel: bool = True,
    ) -> DispatchResult:
        chat_ids = [sub.telegram_chat_id for sub in subscribers]
        delivered_ids: list[str] = []
        failed_ids: list[str] = []
        pruned_ids: list[str] = []

        if isinstance(task_queue, CloudTasksQueue) and chat_ids:
            alert_payload = alert.model_dump(mode="json")
            crop_type_key = alert.crop_type.value if alert.crop_type is not None else "default"
            crop_stage_key = alert.crop_stage.value if alert.crop_stage is not None else "default"
            for idx in range(0, len(chat_ids), chunk_size):
                batch = chat_ids[idx : idx + chunk_size]
                dedup_key = (
                    f"dispatch:{alert.patrol_run_id or 'ad-hoc'}:"
                    f"{alert.commune_id}:{alert.risk_tier.value}:"
                    f"{crop_type_key}:{crop_stage_key}:b{idx // chunk_size}"
                )
                try:
                    task = await task_queue.enqueue_dispatch_batch(
                        alert_payload=alert_payload,
                        chat_ids=batch,
                        dedup_key=dedup_key,
                    )
                    if not task.deduplicated:
                        delivered_ids.extend(batch)
                    else:
                        log.warning("cloud tasks dispatch batch deduplicated: %s", dedup_key)
                except Exception as exc:  # noqa: BLE001 - fall back to direct send on enqueue error
                    log.warning("cloud tasks dispatch enqueue failed, falling back: %s", exc)
                    batch_result = await dispatch_alert_batch(
                        pipeline,
                        bot,
                        alert,
                        batch,
                        max_per_second=max_per_second,
                        concurrency=concurrency,
                        max_retries=max_retries,
                        max_retry_delay=max_retry_delay,
                    )
                    delivered_ids.extend(batch_result.delivered_chat_ids)
                    failed_ids.extend(batch_result.failed_chat_ids)
                    pruned_ids.extend(batch_result.pruned_chat_ids)
        else:
            for idx in range(0, len(chat_ids), chunk_size):
                batch = chat_ids[idx : idx + chunk_size]
                batch_result = await dispatch_alert_batch(
                    pipeline,
                    bot,
                    alert,
                    batch,
                    max_per_second=max_per_second,
                    concurrency=concurrency,
                    max_retries=max_retries,
                    max_retry_delay=max_retry_delay,
                )
                delivered_ids.extend(batch_result.delivered_chat_ids)
                failed_ids.extend(batch_result.failed_chat_ids)
                pruned_ids.extend(batch_result.pruned_chat_ids)

        channel = settings.telegram_broadcast_channel_id if post_to_channel else None
        if channel:
            base = getattr(settings, "web_base_url", None) or DEFAULT_WEB_BASE_URL
            kh_url = commune_deeplink(base, alert.commune_id, locale="km")
            kh_part = alert.bulletin_text.strip()
            kh_footer = ""
            if f"commune?code={alert.commune_id}" not in kh_part:
                kh_footer = f"\n\n🔗 [មើលផែនទីឃុំ និងស្តាប់សារសំឡេង]({kh_url})"
                html_footer_len = len(markdown_to_telegram_html(kh_footer))
                kh_body_budget = max(0, MESSAGE_LIMIT - html_footer_len - 32)
                kh_part = kh_part[:kh_body_budget] + kh_footer

            en_part = (alert.english_bulletin or "").strip()
            if en_part and f"commune?code={alert.commune_id}" not in en_part:
                en_url = commune_deeplink(base, alert.commune_id, locale="en")
                en_part = f"{en_part}\n\n🔗 [Open commune map & voice alert]({en_url})"

            broadcast = format_bilingual_broadcast(kh_part, en_part or None, limit=MESSAGE_LIMIT)
            raw_html_broadcast = markdown_to_telegram_html(broadcast)
            if len(raw_html_broadcast) <= MESSAGE_LIMIT:
                html_broadcast = raw_html_broadcast
                plain_broadcast = _markdown_to_plain_text(broadcast, MESSAGE_LIMIT)
            else:
                # Never cut inside an HTML tag: fall back to Khmer-only bounded cleanly.
                if kh_footer:
                    kh_html_footer = markdown_to_telegram_html(kh_footer)
                    kh_body_html = _render_safe_telegram_html(
                        alert.bulletin_text.strip(),
                        max(0, MESSAGE_LIMIT - len(kh_html_footer)),
                    )
                    html_broadcast = kh_body_html + kh_html_footer
                else:
                    html_broadcast = _render_safe_telegram_html(kh_part, MESSAGE_LIMIT)
                plain_broadcast = _markdown_to_plain_text(kh_part, MESSAGE_LIMIT)
            try:
                await _send_message_safe(
                    bot,
                    _chat_id(channel),
                    html_broadcast,
                    plain_broadcast,
                    max_retries=max_retries,
                    max_retry_delay=max_retry_delay,
                )
            except Exception as exc:  # noqa: BLE001 - channel post is best-effort
                log.warning("broadcast channel post failed: %s", exc)
            else:
                # Pre-warmed clip only (store read or public URL): never cold TTS here.
                channel_audio: bytes | str | None = None
                if alert.audio_url and alert.audio_url.startswith("https://"):
                    channel_audio = alert.audio_url
                elif alert.audio_url:
                    channel_audio = await _audio_bytes(pipeline, alert.audio_url)
                if channel_audio:
                    commune = pipeline.gazetteer.get(alert.commune_id)
                    await _send_audio_nonfatal(
                        bot,
                        _chat_id(channel),
                        channel_audio,
                        filename=f"mekongpulse-{alert.commune_id}.mp3",
                        caption_markdown=bilingual_voice_caption(
                            alert.bulletin_text, alert.english_bulletin
                        ),
                        title=audio_title(
                            alert.commune_id,
                            getattr(commune, "name_kh", None),
                            getattr(commune, "name_en", None),
                        ),
                    )
        return DispatchResult(
            delivered_ids,
            failed_chat_ids=failed_ids,
            pruned_chat_ids=pruned_ids,
        )

    return dispatch
