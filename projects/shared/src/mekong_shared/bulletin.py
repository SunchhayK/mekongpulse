"""Bilingual bulletin composition, Telegram HTML conversion, and Khmer TTS scripts.

Deterministic Khmer and English Markdown templates always work offline and are the
source of truth for Telegram broadcasts, web previews, and tests. Spoken Khmer voice
scripts are generated separately in 100% pure Khmer script (zero Latin characters)
and optionally polished through `ModelRotator` under strict "Khmer only, no new
facts" constraints.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
from datetime import datetime, timedelta, timezone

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

_POLISH_CACHE_TTL_SECONDS = 24 * 3600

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

    async def generate(self, prompt: str) -> str:
        client = self._get_client()
        rotator = rotator_for(
            self._settings.gemini_model_chain,
            state_store=self._state_store,
        )
        last_error: BaseException | None = None
        for model in await rotator.ordered_async():
            try:
                response = await asyncio.to_thread(
                    client.models.generate_content,
                    model=model,
                    contents=prompt,
                )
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

    async def polish_khmer(self, template_text: str) -> str:
        prompt = (
            "អ្នកគឺជាអ្នកជំនាញភាសាខ្មែរដែលសរសេរសារសំឡេងព្រមានទឹកជំនន់សម្រាប់កសិករ។ "
            "សូមកែសម្រួលសារខាងក្រោមឱ្យមានលំហូរធម្មជាតិ សុភាពរាបសា និងងាយស្តាប់ ប្រហែល ៣០ វិនាទី។ "
            "ច្បាប់ដាច់ខាត៖ ប្រើអក្សរខ្មែរ ១០០ ភាគរយ ហាមប្រើពាក្យ ឬអក្សរអង់គ្លេសដាច់ខាត "
            "ហាមប្រើនិមិត្តសញ្ញា ឬតំណភ្ជាប់ ហើយឈ្មោះប្រព័ន្ធត្រូវសរសេរតែ «មេគង្គភលស៍» ប៉ុណ្ណោះ។ "
            "ហាមបន្ថែម ឬកែលេខ ឬការណែនាំថ្មី។ ឆ្លើយត្រង់នឹងអត្ថបទសម្រាប់អានចេញសំឡេងតែប៉ុណ្ណោះ។\n\n"
            f"អត្ថបទដើម៖\n{template_text}"
        )
        polished = await self.generate(prompt)
        sanitized = sanitize_khmer_tts(polished)
        return sanitized or sanitize_khmer_tts(template_text)


class BulletinBuilder:
    _POLISH_CACHE_LIMIT = 512

    def __init__(
        self,
        text_client: GeminiTextClient | None = None,
        *,
        state_store: StateStore | None = None,
    ) -> None:
        self._text = text_client
        self._state_store = state_store
        self._polish_cache: dict[str, str] = {}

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

    async def build_voice_script(
        self,
        commune: Commune,
        risk: CommuneRisk,
        directives: list[Directive],
        station: StationSnapshot | None,
        weather: WeatherSnapshot | None,
        *,
        polish: bool = False,
        force_polish: bool = False,
    ) -> str:
        """Build the 100% pure Khmer spoken voice script (deterministic by default)."""
        script = self.build_voice_script_template(commune, risk, directives, station, weather)
        if polish and self._text is not None:
            cache_key = hashlib.sha256(script.encode("utf-8")).hexdigest()
            cached: str | None = None
            if not force_polish:
                cached = self._polish_cache.get(cache_key)
                if cached is None and self._state_store is not None:
                    stored = await self._state_store.get_json(f"voice_polish:{cache_key}")
                    if isinstance(stored, str) and stored:
                        cached = stored
                        self._polish_cache[cache_key] = stored
            if cached is not None:
                return cached
            try:
                polished = sanitize_khmer_tts(await self._text.polish_khmer(script))
            except Exception:  # noqa: BLE001 - deterministic script remains the source of truth
                return script
            if polished and polished != script:
                if len(self._polish_cache) >= self._POLISH_CACHE_LIMIT:
                    self._polish_cache.pop(next(iter(self._polish_cache)))
                self._polish_cache[cache_key] = polished
                if self._state_store is not None:
                    await self._state_store.set_json(
                        f"voice_polish:{cache_key}",
                        polished,
                        ttl_seconds=_POLISH_CACHE_TTL_SECONDS,
                    )
                script = polished
        return script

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
    ) -> tuple[str, str]:
        """Return deterministic Markdown (khmer, english) written bulletins."""
        return self.build_templates(
            commune,
            risk,
            directives,
            station,
            weather,
            web_base_url=web_base_url,
            generated_at=generated_at,
        )
