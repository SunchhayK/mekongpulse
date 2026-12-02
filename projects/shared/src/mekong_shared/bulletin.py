"""Bilingual bulletin composition, Telegram HTML conversion, and Khmer TTS scripts.

Deterministic Khmer and English Markdown templates always work offline and are the
source of truth for Telegram broadcasts, web previews, and tests. Spoken Khmer voice
scripts are generated separately and deterministically in 100% pure Khmer script
(zero Latin characters).
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import inspect
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Literal

from .cache import StateStore
from .config import Settings
from .model_rotation import create_genai_client, rotator_for
from .models import (
    Commune,
    CommuneRisk,
    Directive,
    FloodReason,
    RiskTier,
    StationSnapshot,
    WeatherSnapshot,
)

log = logging.getLogger("mekongpulse.bulletin")

BRAND_WRITTEN = "Mekong Pulse (មេគង្គភលស៍)"
BRAND_SPOKEN_KH = "មេគង្គ ភលស៍"
BILINGUAL_SEPARATOR = "━━━━━━━━━━━━━━━"
DEFAULT_WEB_BASE_URL = "https://ai-builder-cup-9f8cd.web.app"

_CAMBODIA_TZ = timezone(timedelta(hours=7))

_KH_MONTHS = (
    "",
    "មករា",
    "កុម្ភៈ",
    "មីនា",
    "មេសា",
    "ឧសភា",
    "មិថុនា",
    "កក្កដា",
    "សីហា",
    "កញ្ញា",
    "តុលា",
    "វិច្ឆិកា",
    "ធ្នូ",
)
_EN_MONTHS = (
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

_TIER_HEADING_KH = {
    RiskTier.NORMAL: "ស្ថានភាពទឹកធម្មតា",
    RiskTier.ADVISORY: "សារប្រុងប្រយ័ត្នទឹកជំនន់",
    RiskTier.WARNING: "ប្រកាសព្រមានទឹកជំនន់",
    RiskTier.DANGER: "ប្រកាសអាសន្នទឹកជំនន់",
}
_TIER_HEADING_EN = {
    RiskTier.NORMAL: "Normal Water Status",
    RiskTier.ADVISORY: "Flood Advisory",
    RiskTier.WARNING: "Flood Warning",
    RiskTier.DANGER: "Flood Danger",
}
_TIER_EN_TITLE = {
    RiskTier.NORMAL: "Normal",
    RiskTier.ADVISORY: "Advisory",
    RiskTier.WARNING: "Warning",
    RiskTier.DANGER: "Danger",
}

_REASON_KH = {
    FloodReason.NONE: "លក្ខខណ្ឌធម្មតា",
    FloodReason.RIVER_PULSE: "ទឹកទន្លេឡើងលឿន",
    FloodReason.RIVER_OVERFLOW: "ទឹកទន្លេហូរលើសកម្រិត",
    FloodReason.LOCAL_FLASH_FLOOD: "ហានិភ័យទឹកជំនន់ភ្លាមៗពីភ្លៀងធ្ងន់",
}
_REASON_EN = {
    FloodReason.NONE: "normal conditions",
    FloodReason.RIVER_PULSE: "rapid river rise",
    FloodReason.RIVER_OVERFLOW: "river above warning level",
    FloodReason.LOCAL_FLASH_FLOOD: "localized flash-flood risk from heavy rain",
}
_CONF_LEVEL_KH = {"high": "ខ្ពស់", "medium": "មធ្យម", "low": "ទាប"}
_CONF_LEVEL_EN = {"high": "High", "medium": "Medium", "low": "Low"}

_RIVER_KH = {
    "mekong": "មេគង្គ",
    "bassac": "បាសាក់",
    "tonlesap": "ទន្លេសាប",
    "tonle sap": "ទន្លេសាប",
    "sekong": "សេកុង",
    "stung kamrieng": "ស្ទឹងកំរៀង",
    "stung koy": "ស្ទឹងកុយ",
}
_RIVER_EN = {
    "mekong": "Mekong",
    "bassac": "Bassac",
    "tonlesap": "Tonle Sap",
    "tonle sap": "Tonle Sap",
    "sekong": "Sekong",
    "stung kamrieng": "Stung Kamrieng",
    "stung koy": "Stung Koy",
}

_STATION_KH_BY_ID = {
    "014501": "ស្ទឹងត្រែង",
    "014901": "ក្រចេះ",
    "019802": "កំពង់ចាម",
    "019806": "អ្នកលឿង",
    "020102": "ព្រែកក្ដាម",
    "020106": "កំពង់លួង",
    "033401": "ចតុមុខ",
    "033402": "កោះខែល",
    "430102": "សៀមប៉ាង",
    "550106": "កំរៀង",
    "550107": "ភ្នំកុយ",
}
_STATION_KH_BY_NAME = {
    "stung treng": "ស្ទឹងត្រែង",
    "kratie": "ក្រចេះ",
    "kompong cham": "កំពង់ចាម",
    "kampong cham": "កំពង់ចាម",
    "neak luong": "អ្នកលឿង",
    "prek kdam": "ព្រែកក្ដាម",
    "kampong luong": "កំពង់លួង",
    "kompong luong": "កំពង់លួង",
    "chaktomuk": "ចតុមុខ",
    "koh khel": "កោះខែល",
    "siempang": "សៀមប៉ាង",
    "kamrieng": "កំរៀង",
    "phnom koy": "ភ្នំកុយ",
}

_KH_ORDINALS = ("ទីមួយ", "ទីពីរ", "ទីបី", "ទីបួន")
_KH_DIGITS = str.maketrans("0123456789", "០១២៣៤៥៦៧៨៩")

_SPOKEN_ACTION_KH: dict[str, str] = {
    "EMERGENCY_HARVEST_ACCELERATION": "ប្រញាប់ប្រមូលផលស្រូវទុំមុនទឹកលិចស្រែ",
    "FLOWERING_SUBMERGENCE_PROTECTION": "ការពារស្រូវកំពុងចេញផ្កាកុំឱ្យទឹកលិចកួរ និងផ្អាកការបាចជី",
    "FLOWERING_ADVISORY_INPUT_HOLD": "ផ្អាកការបាចជី និងពិនិត្យភ្លឺស្រូវកំពុងចេញផ្កា",
    "HOLD_CHEMICAL_FERTILIZER": "ផ្អាកការបាចជីគីមីសិន ព្រោះភ្លៀងធ្ងន់នឹងលាងជីអស់",
    "SLUICE_OPEN": "បើកទ្វារទឹក និងសម្អាតប្រឡាយបង្ហូរទឹកចេញពីស្រែ",
    "PROTECT_ASSETS_HIGH_GROUND": "ផ្លាស់គ្រាប់ពូជ ជី និងសត្វពាហនៈទៅទីទួលខ្ពស់",
    "MULTIDAY_FLOOD_PREPARATION": "ត្រៀមគ្រឿងចក្រច្រូតកាត់ និងសម្អាតប្រឡាយទុកជាមុន",
    "ADVISORY_PREPARE_HARVEST": "ត្រៀមគ្រឿងចក្រច្រូតកាត់ និងតាមដានកម្រិតទឹកប្រចាំថ្ងៃ",
    "ADVISORY_WATCH_FIELD_DRAINS": "សម្អាតប្រឡាយបង្ហូរទឹក និងតាមដានព័ត៌មានទឹកប្រចាំថ្ងៃ",
    "MONITOR_NORMAL_OPERATIONS": "បន្តការងារកសិកម្មធម្មតាបានដោយសុវត្ថិភាព",
    "VEGETABLE_EARLY_HARVEST": "ប្រញាប់ប្រមូលផលបន្លែនៅមាត់ទន្លេមុនទឹកលិចរង",
    "VEGETABLE_RAISED_BED_DRAINAGE": "សម្អាតប្រឡាយបង្ហូរទឹក និងលើកម៉ាស៊ីនបូមទឹកទៅទីខ្ពស់",
    "VEGETABLE_HOLD_SPRAY_AND_MULCH": "ផ្អាកការបាចជី និងគ្របការពារកូនបន្លែពីភ្លៀងធ្ងន់",
    "VEGETABLE_ADVISORY_WATCH": "សម្អាតចន្លោះរងបន្លែ និងតាមដានកម្រិតទឹកជាប្រចាំ",
    "LIVESTOCK_EVACUATE_HIGH_GROUND": "ជម្លៀសសត្វពាហនៈទៅទីទួលសុវត្ថិភាពជាបន្ទាន់",
    "LIVESTOCK_PREPARE_RELOCATION": "ត្រៀមផ្លូវជម្លៀសសត្វ និងស្តុកចំណីស្ងួតនៅទីខ្ពស់",
    "LIVESTOCK_SECURE_SHELTER_AND_WATER": "លើកទ្រុងសត្វឱ្យខ្ពស់ និងស្តុកទឹកស្អាតទុកជាមុន",
    "LIVESTOCK_ADVISORY_WATCH": "ពិនិត្យផ្លូវផ្លាស់ទីសត្វ និងត្រៀមចំណីស្ងួតបម្រុង",
}

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_MD_ITALIC_RE = re.compile(r"(^|[\s(>])_([^_\n]+)_(?=$|[\s).,!?:;<])", re.MULTILINE)
_DECIMAL_RE = re.compile(r"(\d+)\.(\d+)")
_URL_RE = re.compile(r"https?://\S+")
_ASCII_LATIN_RE = re.compile(r"[A-Za-z]+")
# Preserve Khmer ZWJ (\u200D) and ZWSP (\u200B) so consonant clusters never split.
_EMOJI_AND_SYMBOL_RE = re.compile(
    r"[\U00010000-\U0010FFFF\u2600-\u27BF\uFE0F*_#•|~`^<>=\[\](){}\\/]+"
)


def river_name_kh(river: str | None) -> str:
    if not river:
        return "មេគង្គ"
    return _RIVER_KH.get(river.strip().lower(), "មេគង្គ")


def river_name_en(river: str | None) -> str:
    if not river:
        return "Mekong"
    key = river.strip().lower()
    return _RIVER_EN.get(key, river.strip())


def station_name_kh(station: StationSnapshot) -> str:
    by_id = _STATION_KH_BY_ID.get(station.station_id)
    if by_id:
        return by_id
    by_name = _STATION_KH_BY_NAME.get((station.name or "").strip().lower())
    if by_name:
        return by_name
    return "ជិតខាង"


def commune_deeplink(
    web_base_url: str | None,
    commune_code: str,
    locale: str = "km",
) -> str:
    """Direct URL to the selected commune page (never the root app)."""
    base = (web_base_url or DEFAULT_WEB_BASE_URL).rstrip("/")
    loc = "en" if locale == "en" else "km"
    return f"{base}/{loc}/commune?code={commune_code}"


def format_cambodia_time(dt: datetime | None = None) -> tuple[str, str]:
    """Return (khmer_time, english_time) in Asia/Phnom_Penh (UTC+7)."""
    now = dt or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(_CAMBODIA_TZ)
    kh = (
        f"{local.day} {_KH_MONTHS[local.month]} {local.year}, "
        f"ម៉ោង {local.hour:02d}:{local.minute:02d} (ម៉ោងនៅកម្ពុជា)"
    )
    en = (
        f"{local.day} {_EN_MONTHS[local.month]} {local.year}, "
        f"{local.hour:02d}:{local.minute:02d} ICT"
    )
    return kh, en


def format_bilingual_broadcast(
    khmer: str,
    english: str | None = None,
    *,
    limit: int = 4096,
) -> str:
    """Combine Khmer first + separator + English below, bounded cleanly to `limit`."""
    kh = (khmer or "").strip()
    en = (english or "").strip()
    if not kh and not en:
        return ""
    if not en:
        return kh[:limit]
    if not kh:
        return en[:limit]
    sep = f"\n\n{BILINGUAL_SEPARATOR}\n\n"
    combined = f"{kh}{sep}{en}"
    if len(combined) <= limit:
        return combined
    if len(kh) >= limit:
        return kh[:limit]
    remaining = limit - len(kh) - len(sep)
    if remaining <= 0:
        return kh[:limit]
    return f"{kh}{sep}{en[:remaining]}"


def markdown_to_telegram_html(text: str) -> str:
    """Convert lightweight Markdown (**bold**, _italic_, [label](url)) to safe Telegram HTML.

    Links are extracted before escaping and italic matching so underscores inside
    URLs are never corrupted.
    """
    if not text:
        return ""

    links: list[tuple[str, str]] = []

    def _stash_link(match: re.Match[str]) -> str:
        idx = len(links)
        links.append((match.group(1), match.group(2)))
        return f"\x00LINK{idx}\x00"

    stashed = _MD_LINK_RE.sub(_stash_link, text)
    escaped = html.escape(stashed, quote=False)
    escaped = _MD_BOLD_RE.sub(r"<b>\1</b>", escaped)
    escaped = _MD_ITALIC_RE.sub(r"\1<i>\2</i>", escaped)

    for idx, (label, url) in enumerate(links):
        safe_label = _MD_BOLD_RE.sub(r"<b>\1</b>", html.escape(label, quote=False))
        safe_url = html.escape(url, quote=True)
        escaped = escaped.replace(
            f"\x00LINK{idx}\x00",
            f'<a href="{safe_url}">{safe_label}</a>',
        )
    return escaped


def to_khmer_digits(text: str) -> str:
    """Convert ASCII numerals to Khmer digits, reading decimals as 'ក្បៀស'."""

    def _decimal(match: re.Match[str]) -> str:
        whole = match.group(1).translate(_KH_DIGITS)
        frac = match.group(2).rstrip("0")
        if not frac:
            return whole
        return f"{whole} ក្បៀស {frac.translate(_KH_DIGITS)}"

    replaced = _DECIMAL_RE.sub(_decimal, text)
    return replaced.translate(_KH_DIGITS)


def sanitize_khmer_tts(text: str) -> str:
    """Guarantee 100% pure Khmer spoken text (zero Latin letters, emojis, or markdown).

    Preserves Khmer joiners (ZWJ/ZWSP) and newline sentence breaks so Gemini TTS
    pauses naturally and pronounces Khmer clusters accurately.
    """
    cleaned = text or ""
    cleaned = re.sub(
        r"Mekong\s*Pulse\s*(?:\(\s*មេគង្គ\s*ភលស៍\s*\))?",
        BRAND_SPOKEN_KH,
        cleaned,
        flags=re.I,
    )
    cleaned = cleaned.replace("មេគង្គភលស៍", BRAND_SPOKEN_KH)
    for eng, kh in _STATION_KH_BY_NAME.items():
        cleaned = re.sub(rf"\b{re.escape(eng)}\b", kh, cleaned, flags=re.I)
    for eng, kh in _RIVER_KH.items():
        cleaned = re.sub(rf"\b{re.escape(eng)}\b", kh, cleaned, flags=re.I)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _EMOJI_AND_SYMBOL_RE.sub(" ", cleaned)
    cleaned = to_khmer_digits(cleaned)
    cleaned = _ASCII_LATIN_RE.sub("", cleaned)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line)


def _rain_intensity_48h(mm: float) -> tuple[str, str]:
    if mm >= 80.0:
        return "ភ្លៀងធ្លាក់ខ្លាំង", "Very heavy rain"
    if mm >= 40.0:
        return "ភ្លៀងធ្លាក់ច្រើន", "Heavy rain"
    if mm >= 15.0:
        return "ភ្លៀងធ្លាក់មធ្យម", "Moderate rain"
    return "ភ្លៀងតិច ឬគ្មានភ្លៀង", "Light or no rain"


def _rain_intensity_7d(mm: float) -> tuple[str, str]:
    if mm >= 180.0:
        return "ភ្លៀងធ្លាក់ខ្លាំងបន្តបន្ទាប់", "Very heavy rain"
    if mm >= 100.0:
        return "ភ្លៀងធ្លាក់ច្រើន", "Heavy rain"
    if mm >= 40.0:
        return "ភ្លៀងធ្លាក់មធ្យម", "Moderate rain"
    return "ភ្លៀងតិច", "Light rain"


def _station_level_lines(station: StationSnapshot) -> tuple[str, str]:
    r_kh = river_name_kh(station.river)
    r_en = river_name_en(station.river)
    s_kh = station_name_kh(station)
    s_en = station.name
    level = station.level_m
    alarm = station.alarm_stage_m
    flood = station.flood_stage_m

    if level >= flood:
        over = level - flood
        kh = (
            f"ទឹកទន្លេ{r_kh} នៅស្ថានីយ៍{s_kh}៖ លើសកម្រិតគ្រោះថ្នាក់ {over:.2f} ម៉ែត្រហើយ "
            f"(កម្ពស់ទឹក {level:.2f} ម៉ែត្រ · កម្រិតគ្រោះថ្នាក់ {flood:.2f} ម៉ែត្រ)"
        )
        en = (
            f"{r_en} River at {s_en}: {over:.2f} m above flood danger level "
            f"(now {level:.2f} m, flood level {flood:.2f} m)"
        )
    elif level >= alarm:
        margin = flood - level
        kh = (
            f"ទឹកទន្លេ{r_kh} នៅស្ថានីយ៍{s_kh}៖ លើសកម្រិតព្រមានហើយ "
            f"នៅសល់តែ {margin:.2f} ម៉ែត្រទៀតដល់កម្រិតគ្រោះថ្នាក់ "
            f"(កម្ពស់ទឹក {level:.2f} ម៉ែត្រ · កម្រិតព្រមាន {alarm:.2f} ម៉ែត្រ)"
        )
        en = (
            f"{r_en} River at {s_en}: Above warning level, only {margin:.2f} m below flood danger "
            f"(now {level:.2f} m, warning level {alarm:.2f} m)"
        )
    else:
        below = alarm - level
        kh = (
            f"ទឹកទន្លេ{r_kh} នៅស្ថានីយ៍{s_kh}៖ នៅសុវត្ថិភាព "
            f"ទាបជាងកម្រិតព្រមាន {below:.2f} ម៉ែត្រ (កម្ពស់ទឹក {level:.2f} ម៉ែត្រ)"
        )
        en = (
            f"{r_en} River at {s_en}: Safe, {below:.2f} m below warning level "
            f"(now {level:.2f} m)"
        )
    return kh, en


def _station_movement_lines(station: StationSnapshot) -> tuple[str, str]:
    rate = station.rate_of_rise_m_per_hr
    cm = max(1, round(abs(rate) * 100))
    if rate >= 0.08:
        return (
            f"ចលនាទឹក៖ កំពុងឡើងលឿន (ប្រហែល {cm} សង់ទីម៉ែត្រក្នុង ១ ម៉ោង)",
            f"Water movement: Rising fast (about {cm} cm per hour)",
        )
    if rate > 0.01:
        return (
            f"ចលនាទឹក៖ កំពុងឡើងថ្នមៗ (ប្រហែល {cm} សង់ទីម៉ែត្រក្នុង ១ ម៉ោង)",
            f"Water movement: Rising slowly (about {cm} cm per hour)",
        )
    if rate <= -0.02:
        return (
            "ចលនាទឹក៖ កំពុងស្រកបន្តិចម្តងៗ",
            "Water movement: Slowly going down",
        )
    return (
        "ចលនាទឹក៖ កម្រិតទឹកនៅថេរ",
        "Water movement: Water level is steady",
    )


class GeminiTextClient:
    """Thin async wrapper around google-genai text generation with ModelRotator."""

    def __init__(
        self,
        settings: Settings,
        *,
        client=None,
        state_store: StateStore | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._state_store = state_store

    def _get_client(self):
        if self._client is None:
            self._client = create_genai_client(self._settings)
        return self._client

    async def generate(self, prompt: str, *, json_mode: bool = False) -> str:
        client = self._get_client()
        chain = self._settings.gemini_model_chain
        if json_mode:
            # Prefer fast lite models for structured JSON bulletin polishing;
            # full reasoning models stay in the chain as fallbacks.
            chain = [m for m in chain if "lite" in m.lower()] + [
                m for m in chain if "lite" not in m.lower()
            ]
        rotator = rotator_for(
            chain,
            state_store=self._state_store,
        )
        last_error: BaseException | None = None
        for model in await rotator.ordered_async():
            try:
                response = await self._generate_once(client, model, prompt, json_mode)
            except Exception as exc:  # noqa: BLE001 - provider failure, rotate
                if not rotator.should_rotate(exc):
                    raise
                log.warning(
                    "Bulletin model %s failed (%s); trying next fallback",
                    model,
                    type(exc).__name__,
                )
                await rotator.mark_failed_async(model, exc)
                last_error = exc
                continue
            await rotator.mark_ok_async(model)
            return (getattr(response, "text", None) or "").strip()
        if last_error is not None:
            raise last_error
        raise RuntimeError("No Gemini model configured")

    async def _generate_once(self, client, model: str, prompt: str, json_mode: bool):
        config = _generation_config(json_mode, thinking=True)
        try:
            return await self._call(client, model, prompt, config)
        except Exception as exc:  # retry once without thinking_config
            if not (_has_thinking(config) and _is_invalid_argument(exc)):
                raise
            log.warning(
                "Bulletin model %s rejected thinking_budget=0 (%s); retrying without it",
                model,
                type(exc).__name__,
            )
            return await self._call(
                client, model, prompt, _generation_config(json_mode, thinking=False)
            )

    @staticmethod
    async def _call(client, model: str, prompt: str, config):
        kwargs = {"model": model, "contents": prompt}
        if config is not None and _accepts_kwarg(client.models.generate_content, "config"):
            kwargs["config"] = config
        return await asyncio.to_thread(client.models.generate_content, **kwargs)


def _generation_config(json_mode: bool, *, thinking: bool):
    """Low-latency polish config; None when google.genai.types is unavailable."""
    try:
        from google.genai import types
    except Exception:  # noqa: BLE001 - SDK missing in minimal/test envs
        return None
    kwargs: dict = {"temperature": 0.2, "max_output_tokens": 1536}
    if json_mode:
        kwargs["response_mime_type"] = "application/json"
    thinking_cls = getattr(types, "ThinkingConfig", None)
    if thinking and thinking_cls is not None:
        kwargs["thinking_config"] = thinking_cls(thinking_budget=0)
    return types.GenerateContentConfig(**kwargs)


def _has_thinking(config) -> bool:
    return config is not None and getattr(config, "thinking_config", None) is not None


def _is_invalid_argument(exc: BaseException) -> bool:
    if getattr(exc, "code", None) == 400:
        return True
    text = f"{getattr(exc, 'status', '')} {exc}".upper()
    return "INVALID_ARGUMENT" in text or ("400" in text and "THINKING" in text)


def _accepts_kwarg(fn, name: str) -> bool:
    """True when ``fn`` takes ``name`` as a keyword (keeps simple test fakes working)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return True  # uninspectable (e.g. C/extension callables): assume the real SDK
    return name in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


# ---- Gemini polish guards (pure, deterministic) ---------------------------
POLISH_CACHE_VERSION = "v1"
POLISH_CACHE_TTL_SECONDS = 6 * 3600
# Negative entries ("use_template") expire sooner so a transient provider
# failure does not pin the plain template for six hours.
POLISH_FALLBACK_CACHE_TTL_SECONDS = 15 * 60
_USE_TEMPLATE = "use_template"  # negative-cache marker returned by _cached_polish
_POLISH_MIN_CHARS = 30
_POLISH_MAX_RATIO = 2.5
_NUMERIC_TOLERANCE = 0.051

_KH_TO_ASCII_DIGITS = str.maketrans("០១២៣៤៥៦៧៨៩", "0123456789")
_NUMBER_RE = re.compile(r"[0-9០-៩]+(?:[.,][0-9០-៩]+)?")
_MD_LINK_TARGET_RE = re.compile(r"\]\(\s*https?://[^\s)]*\s*\)")
_KHMER_SCRIPT_RE = re.compile(r"[ក-៿]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)
# Threshold phrases ("warning level 15.20 m", "below flood danger") name gauge
# stages, not the commune's risk tier, so they are removed before tier checks.
_EN_THRESHOLD_RE = re.compile(
    r"\b(?:below|above|from|to|under|over)\s+(?:the\s+)?(?:flood\s+)?"
    r"(?:danger|warning|alarm)(?:\s+(?:level|stage|line|mark)s?)?\b"
    r"|\b(?:flood\s+)?(?:danger|warning|alarm|flood)\s+(?:level|stage|line|mark)s?\b",
    re.IGNORECASE,
)
_EN_TIER_WORD_RE = re.compile(r"\b(normal|advisory|warning|danger)\b", re.IGNORECASE)
_EN_TIER_BY_WORD = {t.value.lower(): t for t in RiskTier}


def _strip_urls(text: str) -> str:
    return _URL_RE.sub(" ", _MD_LINK_TARGET_RE.sub("]", text))


def _numbers(text: str) -> list[float]:
    out: list[float] = []
    for raw in _NUMBER_RE.findall(_strip_urls(text)):
        try:
            out.append(float(raw.translate(_KH_TO_ASCII_DIGITS).replace(",", ".")))
        except ValueError:  # pragma: no cover - regex guarantees digits
            continue
    return out


def _en_tiers(text: str) -> set[RiskTier]:
    stripped = _EN_THRESHOLD_RE.sub(" ", text)
    return {_EN_TIER_BY_WORD[m.lower()] for m in _EN_TIER_WORD_RE.findall(stripped)}


def _kh_tier_terms(tier: RiskTier) -> tuple[str, ...]:
    terms = [_TIER_HEADING_KH[tier], f"កម្រិត{tier.label_kh}"]
    if tier is RiskTier.DANGER:
        terms.append("អាសន្ន")
    return tuple(terms)


_KH_THRESHOLD_RE = re.compile(
    r"(?:លើស|ក្រោម|ដល់|ជិត|ឈានដល់|ចុះក្រោម)?\s*កម្រិត(?:ប្រុងប្រយ័ត្ន|ព្រមាន|គ្រោះថ្នាក់|ទឹកជំនន់)"
    r"(?:ទឹកជំនន់)?\s*(?:\(\s*[0-9០-៩]+(?:[.,][0-9០-៩]+)?\s*(?:ម៉ែត្រ|m)\s*\)|[0-9០-៩]+(?:[.,][0-9០-៩]+)?\s*(?:ម៉ែត្រ|m))"
    r"|(?:លើស|ក្រោម|ដល់|ជិត|ឈានដល់|ចុះក្រោម)\s*កម្រិត(?:ប្រុងប្រយ័ត្ន|ព្រមាន|គ្រោះថ្នាក់)"
)


def _kh_tiers(text: str) -> set[RiskTier]:
    stripped = _KH_THRESHOLD_RE.sub(" ", text)
    return {t for t in RiskTier if any(term in stripped for term in _kh_tier_terms(t))}


def validate_polished_bulletin(
    polished_kh: str,
    polished_en: str,
    template_kh: str,
    template_en: str,
    risk_tier: RiskTier,
) -> str | None:
    """Return None when an LLM rewrite is safe to publish, else a short reason.

    The deterministic templates are the only source of facts: the rewrite may not
    add numbers, change the risk tier, or leak Latin script into the Khmer text.
    """
    for lang, polished, template in (
        ("khmer", polished_kh, template_kh),
        ("english", polished_en, template_en),
    ):
        if not isinstance(polished, str) or not polished.strip():
            return f"{lang}_empty"
        length = len(polished.strip())
        if length < _POLISH_MIN_CHARS:
            return f"{lang}_too_short"
        if length > _POLISH_MAX_RATIO * max(len(template), _POLISH_MIN_CHARS):
            return f"{lang}_too_long"

    template_urls = set(_URL_RE.findall(template_kh)) | set(_URL_RE.findall(template_en))
    for lang, polished in (("khmer", polished_kh), ("english", polished_en)):
        if any(url not in template_urls for url in _URL_RE.findall(polished)):
            return f"{lang}_unknown_url"

    if not _KHMER_SCRIPT_RE.search(polished_kh):
        return "khmer_missing_khmer_script"
    kh_latin_check = _strip_urls(polished_kh).replace("Mekong Pulse", " ")
    leak = _LATIN_RE.search(kh_latin_check)
    if leak:
        return "khmer_latin_leak"

    # Tier preservation: other tiers' headings are never allowed; other tier
    # words only if the deterministic template already mentions them (e.g. a
    # 7-day outlook "may reach Danger").
    for t, heading in _TIER_HEADING_EN.items():
        if t is not risk_tier and heading.lower() in _EN_THRESHOLD_RE.sub(" ", polished_en).lower():
            return f"english_tier_changed:{t.value}"
    for t, heading in _TIER_HEADING_KH.items():
        if t is not risk_tier and heading in polished_kh:
            return f"khmer_tier_changed:{t.value}"
    extra_en = _en_tiers(polished_en) - _en_tiers(template_en) - {risk_tier}
    if extra_en:
        return f"english_tier_changed:{min(t.value for t in extra_en)}"
    extra_kh = _kh_tiers(polished_kh) - _kh_tiers(template_kh) - {risk_tier}
    if extra_kh:
        return f"khmer_tier_changed:{min(t.value for t in extra_kh)}"
    if risk_tier not in _en_tiers(polished_en):
        return "english_tier_missing"
    if _TIER_HEADING_KH[risk_tier] not in polished_kh and risk_tier.label_kh not in polished_kh:
        return "khmer_tier_missing"

    # Numeric fidelity: every number must come from the templates (rounded) or
    # be a simple difference of two template numbers.
    allowed = set(_numbers(template_kh)) | set(_numbers(template_en))
    diffs = {round(abs(a - b), 6) for a in allowed for b in allowed if a != b}
    candidates = allowed | diffs
    for lang, polished in (("khmer", polished_kh), ("english", polished_en)):
        for value in _numbers(polished):
            if not any(abs(value - c) <= _NUMERIC_TOLERANCE for c in candidates):
                return f"{lang}_unknown_number:{value:g}"
    return None


def _split_footer(text: str) -> tuple[str, str]:
    """Split a template into (body, deterministic link + brand footer)."""
    idx = text.rfind("\n🔗 ")
    if idx < 0:
        return text, ""
    return text[:idx].rstrip(), text[idx:].lstrip("\n")


def _drop_footer_lines(text: str) -> str:
    """Remove link/brand footer lines an LLM may echo; the template footer is re-added."""
    kept = [
        line
        for line in text.splitlines()
        if not line.lstrip().startswith("🔗") and BRAND_WRITTEN not in line
    ]
    return "\n".join(kept).strip()


def _parse_polish_json(raw: str) -> tuple[str, str]:
    text = (raw or "").strip()
    fenced = _JSON_FENCE_RE.match(text)
    if fenced:
        text = fenced.group(1)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise TypeError("polish response is not a JSON object")
    kh, en = data.get("khmer"), data.get("english")
    if not isinstance(kh, str) or not isinstance(en, str):
        raise TypeError("polish response missing khmer/english strings")
    return _drop_footer_lines(kh), _drop_footer_lines(en)


def _polish_prompt(body_kh: str, body_en: str, risk_tier: RiskTier) -> str:
    return (
        "You rewrite official flood bulletins for Cambodian rice farmers.\n"
        "Rewrite the two bulletins below so they read naturally: warm, clear, "
        "empathetic, farmer-ready Khmer and crisp plain English.\n"
        "STRICT RULES:\n"
        "1. Do NOT add, remove, round or change ANY number. Copy every number exactly.\n"
        f"2. Keep the risk tier exactly {risk_tier.value} "
        f"(Khmer heading '{_TIER_HEADING_KH[risk_tier]}', English heading "
        f"'{_TIER_HEADING_EN[risk_tier]}'). Never escalate or downgrade it.\n"
        "3. Keep every action and every fact; add no new facts, places or advice.\n"
        "4. The Khmer text must be 100% Khmer script: no English or Latin letters at all.\n"
        "5. Keep the Markdown structure (emoji, **bold** headings, • bullets). "
        "Do not add links, dates or a footer.\n"
        "6. Keep each text about the same length as the original.\n"
        'Respond with ONLY this JSON object and nothing else: '
        '{"khmer": "<rewritten Khmer bulletin>", "english": "<rewritten English bulletin>"}\n\n'
        f"KHMER BULLETIN:\n{body_kh}\n\nENGLISH BULLETIN:\n{body_en}\n"
    )


class BulletinBuilder:
    def __init__(
        self,
        text_client: GeminiTextClient | None = None,
        *,
        state_store: StateStore | None = None,
    ) -> None:
        self._text = text_client
        self._state_store = state_store

    # ---- deterministic written templates (Markdown) -----------------------
    def build_templates(
        self,
        commune: Commune,
        risk: CommuneRisk,
        directives: list[Directive],
        station: StationSnapshot | None,
        weather: WeatherSnapshot | None,
        *,
        web_base_url: str | None = None,
        generated_at: datetime | None = None,
    ) -> tuple[str, str]:
        time_kh, time_en = format_cambodia_time(generated_at)
        link_kh = commune_deeplink(web_base_url, commune.code, locale="km")
        link_en = commune_deeplink(web_base_url, commune.code, locale="en")

        # --- Khmer (100% Khmer except BRAND_WRITTEN and link URL) ----------
        loc_parts_kh: list[str] = []
        if commune.district_kh:
            loc_parts_kh.append(f"ស្រុក{commune.district_kh}")
        if commune.province_kh:
            loc_parts_kh.append(f"ខេត្ត{commune.province_kh}")
        meta_parts_kh: list[str] = []
        if loc_parts_kh:
            meta_parts_kh.append(f"📍 {', '.join(loc_parts_kh)}")
        if risk.lead_time_hours:
            meta_parts_kh.append(f"⏱ ទឹកអាចមកដល់ក្នុងប្រហែល {risk.lead_time_hours} ម៉ោងទៀត")

        kh: list[str] = [
            f"{risk.tier.emoji} **{_TIER_HEADING_KH[risk.tier]} · ឃុំ{commune.name_kh}**"
        ]
        if meta_parts_kh:
            kh.append(" · ".join(meta_parts_kh))

        if directives:
            kh.append("")
            kh.append("**អ្វីដែលត្រូវធ្វើឥឡូវនេះ**")
            for d in directives:
                kh.append(f"• **{d.title_kh}**៖ {d.instruction_kh}")

        situation_kh: list[str] = []
        if station is not None:
            lvl_kh, _ = _station_level_lines(station)
            mov_kh, _ = _station_movement_lines(station)
            situation_kh.append(f"• {lvl_kh}")
            situation_kh.append(f"• {mov_kh}")
        if weather is not None:
            r48_kh, _ = _rain_intensity_48h(weather.precipitation_48h_mm)
            r7d_kh, _ = _rain_intensity_7d(weather.precipitation_7d_mm)
            situation_kh.append(
                f"• ភ្លៀង ២ ថ្ងៃខាងមុខ៖ {r48_kh} ({weather.precipitation_48h_mm:.0f} ម.ម) · "
                f"សរុប ៧ ថ្ងៃ៖ {r7d_kh} ({weather.precipitation_7d_mm:.0f} ម.ម)"
            )
        if risk.forecast_tier is not None and risk.forecast_tier.severity >= RiskTier.ADVISORY.severity:
            days = risk.forecast_lead_days or risk.forecast_horizon_days
            situation_kh.append(
                f"• ទំនោរ ៧ ថ្ងៃខាងមុខ៖ អាចឈានដល់កម្រិត{risk.forecast_tier.label_kh} "
                f"ក្នុងប្រហែល {days} ថ្ងៃទៀត"
            )
        if risk.confidence_score is not None:
            lvl_kh = _CONF_LEVEL_KH.get(risk.confidence_level or "", "មធ្យម")
            situation_kh.append(f"• ភាពជឿជាក់នៃការព្យាករណ៍៖ {lvl_kh} ({risk.confidence_score}%)")
        if risk.reason is not FloodReason.NONE and station is None:
            situation_kh.append(f"• មូលហេតុ៖ {_REASON_KH.get(risk.reason, '')}")
        if risk.estimated:
            situation_kh.append("• ⚠️ ទិន្នន័យប៉ាន់ស្មានពីស្ថានីយ៍ជិតខាង សូមប្រុងប្រយ័ត្នជាមុន")

        if situation_kh:
            kh.append("")
            kh.append("**ស្ថានភាពទឹក និងភ្លៀង**")
            kh.extend(situation_kh)

        kh.append("")
        kh.append(f"🔗 [មើលផែនទីឃុំ និងស្តាប់សារសំឡេង]({link_kh})")
        kh.append(f"_{BRAND_WRITTEN} · {time_kh}_")

        # --- English (100% English except BRAND_WRITTEN) -------------------
        loc_parts_en: list[str] = []
        if commune.district_en:
            loc_parts_en.append(f"{commune.district_en} District")
        if commune.province_en:
            loc_parts_en.append(f"{commune.province_en} Province")
        meta_parts_en: list[str] = []
        if loc_parts_en:
            meta_parts_en.append(f"📍 {', '.join(loc_parts_en)}")
        if risk.lead_time_hours:
            meta_parts_en.append(f"⏱ Water may arrive in ~{risk.lead_time_hours} hours")

        en: list[str] = [
            f"{risk.tier.emoji} **{_TIER_HEADING_EN[risk.tier]} · {commune.name_en} Commune**"
        ]
        if meta_parts_en:
            en.append(" · ".join(meta_parts_en))

        if directives:
            en.append("")
            en.append("**What to do now**")
            for d in directives:
                en.append(f"• **{d.title_en}**: {d.instruction_en}")

        situation_en: list[str] = []
        if station is not None:
            _, lvl_en = _station_level_lines(station)
            _, mov_en = _station_movement_lines(station)
            situation_en.append(f"• {lvl_en}")
            situation_en.append(f"• {mov_en}")
        if weather is not None:
            _, r48_en = _rain_intensity_48h(weather.precipitation_48h_mm)
            _, r7d_en = _rain_intensity_7d(weather.precipitation_7d_mm)
            situation_en.append(
                f"• Next 2 days rain: {r48_en} ({weather.precipitation_48h_mm:.0f} mm) · "
                f"7-day total: {r7d_en} ({weather.precipitation_7d_mm:.0f} mm)"
            )
        if risk.forecast_tier is not None and risk.forecast_tier.severity >= RiskTier.ADVISORY.severity:
            days = risk.forecast_lead_days or risk.forecast_horizon_days
            tier_label = _TIER_EN_TITLE[risk.forecast_tier]
            situation_en.append(f"• 7-day outlook: May reach {tier_label} in about {days} days")
        if risk.confidence_score is not None:
            lvl_en = _CONF_LEVEL_EN.get(risk.confidence_level or "", "Medium")
            situation_en.append(f"• Forecast reliability: {lvl_en} ({risk.confidence_score}%)")
        if risk.reason is not FloodReason.NONE and station is None:
            situation_en.append(f"• Cause: {_REASON_EN.get(risk.reason, '')}")
        if risk.estimated:
            situation_en.append("• ⚠️ Estimated reading from a nearby station; take precautions early")

        if situation_en:
            en.append("")
            en.append("**Water & rain situation**")
            en.extend(situation_en)

        en.append("")
        en.append(f"🔗 [Open commune map & voice alert]({link_en})")
        en.append(f"_{BRAND_WRITTEN} · {time_en}_")

        return "\n".join(kh), "\n".join(en)

    # ---- pure Khmer spoken voice script (TTS) -----------------------------
    def build_voice_script_template(
        self,
        commune: Commune,
        risk: CommuneRisk,
        directives: list[Directive],
        station: StationSnapshot | None,
        weather: WeatherSnapshot | None,
    ) -> str:
        """Build a concise (~15-20s), 100% pure Khmer spoken script with line pauses."""
        loc_bits = [f"ឃុំ{commune.name_kh}"]
        if commune.province_kh:
            loc_bits.append(f"ខេត្ត{commune.province_kh}")
        loc_phrase = " ".join(loc_bits)

        lines: list[str] = [
            f"សួស្តីបងប្អូននៅ{loc_phrase}។ នេះជាសារពី {BRAND_SPOKEN_KH}។"
        ]

        status_parts: list[str] = []
        if risk.tier is RiskTier.NORMAL:
            status_parts.append("ពេលនេះស្ថានភាពទឹកនៅឃុំរបស់បងប្អូនមានសុវត្ថិភាព និងធម្មតា។")
        else:
            status_parts.append(f"ពេលនេះឃុំរបស់បងប្អូនមានកម្រិត{risk.tier.label_kh}ទឹកជំនន់។")
            if station is not None:
                r_kh = river_name_kh(station.river)
                if station.rate_of_rise_m_per_hr >= 0.08:
                    status_parts.append(f"ទឹកទន្លេ{r_kh}កំពុងឡើងលឿន។")
                elif station.rate_of_rise_m_per_hr > 0.01:
                    status_parts.append(f"ទឹកទន្លេ{r_kh}កំពុងឡើងថ្នមៗ។")
            if risk.lead_time_hours:
                status_parts.append(f"ទឹកអាចមកដល់ក្នុងប្រហែល {risk.lead_time_hours} ម៉ោងទៀត។")
            elif weather is not None and weather.precipitation_48h_mm >= 40.0:
                status_parts.append("ក្នុងពីរថ្ងៃខាងមុខ នឹងមានភ្លៀងធ្លាក់ច្រើន។")
        lines.append(" ".join(status_parts))

        spoken_directives = directives[:3]
        if spoken_directives:
            if len(spoken_directives) == 1:
                phrase = _SPOKEN_ACTION_KH.get(
                    spoken_directives[0].action_code, spoken_directives[0].title_kh
                )
                lines.append(f"សូមបងប្អូន{phrase}។")
            else:
                step_parts: list[str] = []
                for idx, d in enumerate(spoken_directives):
                    ordinal = _KH_ORDINALS[idx] if idx < len(_KH_ORDINALS) else ""
                    phrase = _SPOKEN_ACTION_KH.get(d.action_code, d.title_kh)
                    step_parts.append(f"{ordinal} {phrase}។".strip())
                lines.append(" ".join(step_parts))

        lines.append("សូមបងប្អូនរក្សាសុវត្ថិភាព និងតាមដានសារបន្ទាប់។")
        return sanitize_khmer_tts("\n".join(lines))

    # thinking_budget=0 + JSON mode typically completes in 1-2.5s; 8s covers cold Vertex calls.
    polish_timeout_seconds: float = 8.0

    async def build(
        self,
        commune: Commune,
        risk: CommuneRisk,
        directives: list[Directive],
        station: StationSnapshot | None,
        weather: WeatherSnapshot | None,
        *,
        force_polish: bool = False,
        web_base_url: str | None = None,
        generated_at: datetime | None = None,
        polish_mode: Literal["auto", "cache_only", "off"] = "auto",
    ) -> tuple[str, str]:
        """Return Markdown (khmer, english) written bulletins.

        The deterministic templates are always built first and returned unless a
        Gemini rewrite passes every grounding/purity guard. Polishing only runs
        with a text client, for WARNING+ tiers or when ``force_polish`` is set.

        ``polish_mode``: ``"auto"`` checks the cache then calls Gemini;
        ``"cache_only"`` serves a warm cached rewrite but never calls Gemini;
        ``"off"`` returns the templates without touching cache or Gemini.
        """
        template_kh, template_en = self.build_templates(
            commune,
            risk,
            directives,
            station,
            weather,
            web_base_url=web_base_url,
            generated_at=generated_at,
        )
        if self._text is None or polish_mode == "off":
            return template_kh, template_en
        if not force_polish and risk.tier.severity < RiskTier.WARNING.severity:
            return template_kh, template_en

        body_kh, footer_kh = _split_footer(template_kh)
        body_en, footer_en = _split_footer(template_en)
        digest = hashlib.sha256(f"{body_kh}\x00{body_en}".encode()).hexdigest()[:20]
        cache_key = (
            f"bulletin_polish:{POLISH_CACHE_VERSION}:{commune.code}:{risk.tier.value}:{digest}"
        )

        polished: tuple[str, str] | None = None
        if not force_polish or polish_mode == "cache_only":
            cached = await self._cached_polish(cache_key)
            if cached == _USE_TEMPLATE:
                return template_kh, template_en
            polished = cached
        if polished is None and polish_mode == "cache_only":
            return template_kh, template_en
        if polished is None:
            reason: str | None = None
            started = time.monotonic()
            prompt = _polish_prompt(body_kh, body_en, risk.tier)
            generate = self._text.generate
            call = (
                generate(prompt, json_mode=True)
                if _accepts_kwarg(generate, "json_mode")
                else generate(prompt)
            )
            try:
                raw = await asyncio.wait_for(call, timeout=self.polish_timeout_seconds)
                polished = _parse_polish_json(raw)
            except TimeoutError:
                reason = "timeout"
            except Exception as exc:  # noqa: BLE001 - polishing must never break bulletins
                reason = f"{type(exc).__name__}: {exc}"[:200]
            if polished is not None:
                rejection = validate_polished_bulletin(
                    polished[0], polished[1], body_kh, body_en, risk.tier
                )
                if rejection is not None:
                    reason = f"guard:{rejection}"
            if reason is not None:
                await self._store_cache(
                    cache_key,
                    {"use_template": True, "reason": reason},
                    ttl_seconds=POLISH_FALLBACK_CACHE_TTL_SECONDS,
                )
                return self._fallback(commune, risk, reason, template_kh, template_en)
            await self._store_cache(
                cache_key, {"khmer": polished[0], "english": polished[1]}
            )
            log.info(
                "BULLETIN_POLISH_OK commune=%s tier=%s elapsed_ms=%d",
                commune.code,
                risk.tier.value,
                int((time.monotonic() - started) * 1000),
            )

        kh, en = polished
        return _join_footer(kh, footer_kh), _join_footer(en, footer_en)

    async def _cached_polish(self, key: str) -> tuple[str, str] | str | None:
        """Return cached polish, ``_USE_TEMPLATE`` for a negative entry, or None."""
        if self._state_store is None:
            return None
        try:
            cached = await self._state_store.get_json(key)
        except Exception:  # noqa: BLE001 - cache miss on store failure
            log.warning("Bulletin polish cache read failed for %s", key)
            return None
        if not isinstance(cached, dict):
            return None
        if cached.get("use_template") is True:
            return _USE_TEMPLATE
        if isinstance(cached.get("khmer"), str) and isinstance(cached.get("english"), str):
            return cached["khmer"], cached["english"]
        return None

    async def _store_cache(
        self, key: str, value: dict, *, ttl_seconds: int = POLISH_CACHE_TTL_SECONDS
    ) -> None:
        if self._state_store is None:
            return
        try:
            await self._state_store.set_json(key, value, ttl_seconds=ttl_seconds)
        except Exception:  # noqa: BLE001 - caching is best-effort
            log.warning("Bulletin polish cache write failed for %s", key)

    @staticmethod
    def _fallback(
        commune: Commune,
        risk: CommuneRisk,
        reason: str,
        template_kh: str,
        template_en: str,
    ) -> tuple[str, str]:
        log.warning(
            "BULLETIN_POLISH_FALLBACK commune=%s tier=%s reason=%s",
            commune.code,
            risk.tier.value,
            reason,
        )
        return template_kh, template_en


def _join_footer(body: str, footer: str) -> str:
    return f"{body.rstrip()}\n\n{footer}" if footer else body
