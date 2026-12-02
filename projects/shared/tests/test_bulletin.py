"""Bilingual bulletin templates, pure-Khmer voice scripts, and Telegram HTML helpers."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timezone

from mekong_shared.agronomy import AgriDecisionEngine
from mekong_shared.bulletin import (
    BILINGUAL_SEPARATOR,
    BRAND_SPOKEN_KH,
    BRAND_WRITTEN,
    POLISH_CACHE_TTL_SECONDS,
    POLISH_FALLBACK_CACHE_TTL_SECONDS,
    BulletinBuilder,
    GeminiTextClient,
    format_bilingual_broadcast,
    markdown_to_telegram_html,
    sanitize_khmer_tts,
    validate_polished_bulletin,
)
from mekong_shared.cache import InMemoryStateStore
from mekong_shared.models import (
    Commune,
    CommuneRisk,
    CropStage,
    FloodReason,
    RiskTier,
    StationSnapshot,
    WeatherSnapshot,
)


def _commune() -> Commune:
    return Commune(
        code="030502",
        name_kh="កំពង់ចាម",
        name_en="Kampong Cham",
        district_kh="កំពង់ចាម",
        district_en="Kampong Cham",
        province_kh="កំពង់ចាម",
        province_en="Kampong Cham",
        province_code="03",
        nearest_station_id="019802",
        has_boundary=True,
    )


def _risk(tier: RiskTier) -> CommuneRisk:
    return CommuneRisk(
        commune_code="030502",
        commune_name_kh="កំពង់ចាម",
        commune_name_en="Kampong Cham",
        province="Kampong Cham",
        tier=tier,
        score=70,
        reason=FloodReason.RIVER_OVERFLOW,
        lead_time_hours=35,
        drivers=["level 15.50m >= alarm stage 15.20m"],
        station_id="019802",
        station_level_m=15.5,
        updated_at=datetime.now(timezone.utc),
    )


def _station() -> StationSnapshot:
    return StationSnapshot(
        station_id="019802",
        name="Kompong Cham",
        river="Mekong",
        level_m=15.5,
        alarm_stage_m=15.2,
        flood_stage_m=16.2,
        rate_of_rise_m_per_hr=0.02,
        recorded_at=datetime.now(timezone.utc),
    )


def _weather() -> WeatherSnapshot:
    return WeatherSnapshot(
        province_code="03",
        latitude=12.0,
        longitude=105.46,
        precipitation_48h_mm=15.0,
        precipitation_7d_mm=25.0,
        max_rain_24h_mm=10.0,
        soil_moisture_pct=55.0,
        fetched_at=datetime.now(timezone.utc),
    )


def test_templates_are_structured_language_pure_and_plain():
    engine = AgriDecisionEngine()
    directives = engine.evaluate(RiskTier.WARNING, CropStage.RIPENING, lead_time_hours=35)
    builder = BulletinBuilder()
    kh, en = builder.build_templates(
        _commune(),
        _risk(RiskTier.WARNING),
        directives,
        _station(),
        _weather(),
        web_base_url="https://web.example",
    )

    # Khmer bulletin: pure Khmer (only brand + URL allowed in Latin), action-first, plain water meaning
    assert "កំពង់ចាម" in kh
    assert "ប្រកាសព្រមានទឹកជំនន់" in kh
    assert "អ្វីដែលត្រូវធ្វើឥឡូវនេះ" in kh
    assert "ប្រមូលផល" in kh
    assert "15.50" in kh and "0.70" in kh  # level + margin to flood danger
    assert "2 សង់ទីម៉ែត្រ" in kh  # cm/hr instead of opaque m/hr
    assert "35" in kh
    assert "https://web.example/km/commune?code=030502" in kh
    assert BRAND_WRITTEN in kh
    assert "(សម្រាប់មន្ត្រី)" not in kh
    assert "UTC" not in kh
    kh_no_brand_or_url = re.sub(r"https?://\S+", "", kh).replace(BRAND_WRITTEN, "")
    assert not re.search(r"[A-Za-z]", kh_no_brand_or_url), f"Stray Latin in Khmer: {kh_no_brand_or_url}"

    # English bulletin: pure English (only brand Khmer in parentheses), action-first, plain meaning
    assert "Kampong Cham" in en
    assert "Flood Warning" in en
    assert "What to do now" in en
    assert "Harvest" in en
    assert "0.70 m below flood danger" in en
    assert "about 2 cm per hour" in en
    assert "https://web.example/en/commune?code=030502" in en
    assert BRAND_WRITTEN in en
    assert "(Officers)" not in en
    assert "ICT" in en
    en_no_brand = en.replace(BRAND_WRITTEN, "")
    assert not re.search(r"[\u1780-\u17FF]", en_no_brand), f"Stray Khmer in English: {en_no_brand}"


def test_template_without_station_or_weather_still_renders():
    builder = BulletinBuilder()
    engine = AgriDecisionEngine()
    directives = engine.evaluate(RiskTier.NORMAL, CropStage.TILLERING)
    kh, en = builder.build_templates(_commune(), _risk(RiskTier.NORMAL), directives, None, None)
    assert "ធម្មតា" in kh
    assert "Normal Water Status" in en


def test_voice_script_is_100_percent_khmer_with_zero_latin():
    engine = AgriDecisionEngine()
    directives = engine.evaluate(RiskTier.WARNING, CropStage.RIPENING, lead_time_hours=12)
    builder = BulletinBuilder()
    risk = _risk(RiskTier.WARNING).model_copy(
        update={
            "lead_time_hours": 12,
            "forecast_tier": RiskTier.DANGER,
            "forecast_lead_days": 3,
            "confidence_score": 84,
            "confidence_level": "high",
        }
    )
    weather = _weather().model_copy(update={"precipitation_48h_mm": 65.0})
    script = builder.build_voice_script_template(
        _commune(), risk, directives, _station(), weather
    )
    assert BRAND_SPOKEN_KH in script
    assert "Mekong" not in script
    assert not re.search(r"[A-Za-z]", script), f"Found Latin in TTS script: {script}"
    assert "\n" in script  # natural line pauses for clean Khmer pronunciation
    assert len(script) <= 380  # concise ~15-20s spoken clip for fast TTS
    assert "ទីមួយ" in script and "ទីពីរ" in script
    assert "84" not in script and "៨៤" not in script  # confidence omitted from spoken audio


def test_sanitize_khmer_tts_strips_latin_urls_and_preserves_zwj_and_newlines():
    raw = "Mekong Pulse (មេគង្គភលស៍)\nនៅ Koh Khel\u200d 15.50 m [link](https://example.com/a_b) **WARNING**"
    cleaned = sanitize_khmer_tts(raw)
    assert not re.search(r"[A-Za-z]", cleaned)
    assert BRAND_SPOKEN_KH in cleaned
    assert "កោះខែល\u200d" in cleaned  # ZWJ preserved
    assert "\n" in cleaned  # sentence break preserved
    assert "១៥ ក្បៀស ៥" in cleaned
    assert "https://" not in cleaned


def test_markdown_to_telegram_html_preserves_underscores_in_urls_and_escapes():
    md = (
        "🟠 **Flood Warning** <script> & alert\n"
        "🔗 [Open map](https://example.com/km/commune_page?code=030502&foo=1)\n"
        "_Mekong Pulse (មេគង្គភលស៍) · 29 Nov 2026_"
    )
    rendered = markdown_to_telegram_html(md)
    assert "<b>Flood Warning</b>" in rendered
    assert "&lt;script&gt; &amp; alert" in rendered
    assert '<a href="https://example.com/km/commune_page?code=030502&amp;foo=1">Open map</a>' in rendered
    assert "<i>Mekong Pulse (មេគង្គភលស៍) · 29 Nov 2026</i>" in rendered


def test_format_bilingual_broadcast_puts_khmer_first_with_separator():
    combined = format_bilingual_broadcast("សារខ្មែរ", "English alert")
    assert combined == f"សារខ្មែរ\n\n{BILINGUAL_SEPARATOR}\n\nEnglish alert"


async def test_gemini_text_client_rotates_on_429_and_503(tmp_path):
    """BUG-11: GeminiTextClient.generate() rotates through ModelRotator on 429/503."""
    from types import SimpleNamespace
    from mekong_shared.config import Settings

    class _RotatingModels:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def generate_content(self, *, model, contents):
            self.calls.append(model)
            if model == "unit-bulletin-primary":
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            if model == "unit-bulletin-secondary":
                raise RuntimeError("503 UNAVAILABLE")
            return SimpleNamespace(text="  សារខ្មែរបានកែសម្រួល  ")

    settings = Settings(
        _env_file=None,
        environment="development",
        data_dir=tmp_path,
        audio_dir=tmp_path / "audio",
        gemini_api_key="test-key",
        use_vertex_ai=False,
        gemini_text_model="unit-bulletin-primary",
        gemini_fallback_models="unit-bulletin-secondary,unit-bulletin-tertiary",
    )
    models = _RotatingModels()
    client = GeminiTextClient(settings, client=SimpleNamespace(models=models))
    out = await client.generate("hello")
    assert out == "សារខ្មែរបានកែសម្រួល"
    assert models.calls == [
        "unit-bulletin-primary",
        "unit-bulletin-secondary",
        "unit-bulletin-tertiary",
    ]


def test_templates_include_7day_rain_multiday_outlook_and_reliability():
    engine = AgriDecisionEngine()
    risk = _risk(RiskTier.WARNING).model_copy(
        update={
            "forecast_tier": RiskTier.DANGER,
            "forecast_lead_days": 5,
            "confidence_score": 84,
            "confidence_level": "high",
        }
    )
    weather = _weather().model_copy(update={"precipitation_7d_mm": 195.0})
    directives = engine.evaluate(
        RiskTier.WARNING,
        CropStage.RIPENING,
        rain_7d_mm=195.0,
        forecast_tier=RiskTier.DANGER,
        forecast_lead_days=5,
    )
    kh, en = BulletinBuilder().build_templates(_commune(), risk, directives, _station(), weather)
    assert "195 ម.ម" in kh and "195 mm" in en
    assert "ខ្ពស់ (84%)" in kh and "High (84%)" in en
    assert "5 ថ្ងៃ" in kh and "about 5 days" in en
    assert "គ្រោះថ្នាក់" in kh and "Danger" in en
    assert "DANGER" not in kh


# ---- Gemini polish: grounding + purity guards -----------------------------

_FIXED_AT = datetime(2026, 11, 29, 3, 15, tzinfo=UTC)
_KH_EXTRA = "សូមបងប្អូនអានសារនេះដោយយកចិត្តទុកដាក់។"


class _FakeText:
    def __init__(self, response=None, *, exc: BaseException | None = None, delay: float = 0.0):
        self.response = response
        self.exc = exc
        self.delay = delay
        self.prompts: list[str] = []

    async def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.exc is not None:
            raise self.exc
        return self.response


def _inputs(tier: RiskTier = RiskTier.WARNING):
    directives = AgriDecisionEngine().evaluate(tier, CropStage.RIPENING, lead_time_hours=35)
    return _commune(), _risk(tier), directives, _station(), _weather()


def _templates(tier: RiskTier = RiskTier.WARNING) -> tuple[str, str]:
    return BulletinBuilder().build_templates(*_inputs(tier), generated_at=_FIXED_AT)


def _body(text: str) -> str:
    return text[: text.rfind("\n🔗 ")].rstrip()


def _footer(text: str) -> str:
    return text[text.rfind("\n🔗 ") + 1 :]


def _good_polish(tier: RiskTier = RiskTier.WARNING) -> tuple[str, str]:
    kh, en = _templates(tier)
    polished_kh = f"{_body(kh)}\n{_KH_EXTRA}"
    polished_en = _body(en).replace("What to do now", "Please act now") + "\nStay safe."
    return polished_kh, polished_en


async def _build(text_client, *, tier=RiskTier.WARNING, state_store=None, force_polish=False):
    builder = BulletinBuilder(text_client, state_store=state_store)
    return await builder.build(
        *_inputs(tier), force_polish=force_polish, generated_at=_FIXED_AT
    )


def _json(kh: str, en: str) -> str:
    return json.dumps({"khmer": kh, "english": en}, ensure_ascii=False)


async def test_polish_valid_gemini_json_returns_polished_with_official_footer():
    pkh, pen = _good_polish()
    fake = _FakeText(f"```json\n{_json(pkh, pen)}\n```")
    kh, en = await _build(fake)
    tkh, ten = _templates()

    assert len(fake.prompts) == 1
    assert '{"khmer"' in fake.prompts[0] and "WARNING" in fake.prompts[0]
    assert _KH_EXTRA in kh and "Please act now" in en
    # Deterministic link + brand footer are always re-attached intact, exactly once.
    assert kh.endswith(_footer(tkh)) and en.endswith(_footer(ten))
    assert kh.count("https://") == 1 and en.count("https://") == 1


async def test_polish_echoed_footer_is_not_duplicated():
    pkh, pen = _good_polish()
    tkh, ten = _templates()
    fake = _FakeText(_json(f"{pkh}\n\n{_footer(tkh)}", f"{pen}\n\n{_footer(ten)}"))
    kh, en = await _build(fake)
    assert _KH_EXTRA in kh
    assert kh.count("https://") == 1 and en.count("https://") == 1


async def test_polish_hallucinated_number_falls_back_to_template(caplog):
    pkh, pen = _good_polish()
    fake = _FakeText(_json(pkh, pen + "\nWater may rise 999 cm."))
    with caplog.at_level(logging.WARNING, logger="mekongpulse.bulletin"):
        result = await _build(fake)
    assert result == _templates()
    assert "BULLETIN_POLISH_FALLBACK" in caplog.text
    assert "english_unknown_number:999" in caplog.text


async def test_polish_khmer_digit_hallucination_falls_back():
    pkh, pen = _good_polish()
    fake = _FakeText(_json(pkh + "\nទឹកអាចឡើង ៩៩៩ សង់ទីម៉ែត្រ។", pen))
    assert await _build(fake) == _templates()


async def test_polish_escalated_tier_falls_back(caplog):
    pkh, pen = _good_polish()
    escalated_en = pen.replace("Flood Warning", "Flood Danger")
    with caplog.at_level(logging.WARNING, logger="mekongpulse.bulletin"):
        assert await _build(_FakeText(_json(pkh, escalated_en))) == _templates()
    assert "english_tier_changed:DANGER" in caplog.text

    escalated_kh = pkh.replace("ប្រកាសព្រមានទឹកជំនន់", "ប្រកាសអាសន្នទឹកជំនន់")
    assert await _build(_FakeText(_json(escalated_kh, pen))) == _templates()


async def test_polish_downgraded_tier_falls_back():
    pkh, pen = _good_polish()
    downgraded_en = pen.replace("Flood Warning", "Flood Advisory")
    assert await _build(_FakeText(_json(pkh, downgraded_en))) == _templates()
    downgraded_kh = pkh.replace("ប្រកាសព្រមានទឹកជំនន់", "សារប្រុងប្រយ័ត្នទឹកជំនន់")
    assert await _build(_FakeText(_json(downgraded_kh, pen))) == _templates()


async def test_polish_latin_leak_in_khmer_falls_back(caplog):
    pkh, pen = _good_polish()
    with caplog.at_level(logging.WARNING, logger="mekongpulse.bulletin"):
        assert await _build(_FakeText(_json(pkh + " Flood alert", pen))) == _templates()
    assert "khmer_latin_leak" in caplog.text


async def test_polish_timeout_falls_back(caplog):
    pkh, pen = _good_polish()
    builder = BulletinBuilder(_FakeText(_json(pkh, pen), delay=1.0))
    builder.polish_timeout_seconds = 0.01
    with caplog.at_level(logging.WARNING, logger="mekongpulse.bulletin"):
        result = await builder.build(*_inputs(), generated_at=_FIXED_AT)
    assert result == _templates()
    assert "reason=timeout" in caplog.text


async def test_polish_provider_error_and_malformed_json_fall_back(caplog):
    with caplog.at_level(logging.WARNING, logger="mekongpulse.bulletin"):
        assert await _build(_FakeText(exc=RuntimeError("503 UNAVAILABLE"))) == _templates()
        assert await _build(_FakeText("not json at all")) == _templates()
        assert await _build(_FakeText('["khmer", "english"]')) == _templates()
    assert "RuntimeError: 503 UNAVAILABLE" in caplog.text
    assert "JSONDecodeError" in caplog.text


async def test_polish_gating_skips_gemini_below_warning_unless_forced():
    fake = _FakeText(exc=AssertionError("must not be called"))
    assert await _build(fake, tier=RiskTier.ADVISORY) == _templates(RiskTier.ADVISORY)
    assert fake.prompts == []
    assert await _build(None) == _templates()  # no text client -> templates

    pkh, pen = _good_polish(RiskTier.ADVISORY)
    forced = _FakeText(_json(pkh, pen))
    kh, _ = await _build(forced, tier=RiskTier.ADVISORY, force_polish=True)
    assert len(forced.prompts) == 1 and _KH_EXTRA in kh


async def test_polish_cache_avoids_duplicate_calls_unless_forced():
    store = InMemoryStateStore()
    pkh, pen = _good_polish()
    fake = _FakeText(_json(pkh, pen))

    first = await _build(fake, state_store=store)
    second = await _build(fake, state_store=store)
    assert first == second and _KH_EXTRA in first[0]
    assert len(fake.prompts) == 1

    await _build(fake, state_store=store, force_polish=True)
    assert len(fake.prompts) == 2



async def test_polish_guard_rejection_is_negatively_cached():
    store = InMemoryStateStore()
    pkh, pen = _good_polish()
    bad = _FakeText(_json(pkh + " Flood", pen))

    assert await _build(bad, state_store=store) == _templates()
    assert len(bad.prompts) == 1
    # Second build serves the template straight from the negative cache: 0 LLM calls.
    assert await _build(bad, state_store=store) == _templates()
    assert len(bad.prompts) == 1

    # force_polish bypasses the negative cache.
    await _build(bad, state_store=store, force_polish=True)
    assert len(bad.prompts) == 2


async def test_polish_timeout_is_negatively_cached(caplog):
    store = InMemoryStateStore()
    pkh, pen = _good_polish()
    slow = _FakeText(_json(pkh, pen), delay=1.0)
    builder = BulletinBuilder(slow, state_store=store)
    builder.polish_timeout_seconds = 0.01

    with caplog.at_level(logging.WARNING, logger="mekongpulse.bulletin"):
        first = await builder.build(*_inputs(), generated_at=_FIXED_AT)
    assert first == _templates() and "reason=timeout" in caplog.text
    assert len(slow.prompts) == 1

    second = await builder.build(*_inputs(), generated_at=_FIXED_AT)
    assert second == _templates()
    assert len(slow.prompts) == 1


async def test_polish_negative_cache_sentinel_shape_and_default_timeout():
    store = InMemoryStateStore()
    builder = BulletinBuilder(_FakeText(exc=RuntimeError("boom")), state_store=store)
    assert builder.polish_timeout_seconds == 8.0
    seen: list[tuple[str, dict, int | None]] = []
    original = store.set_json

    async def _spy(key, value, ttl_seconds=None):
        seen.append((key, value, ttl_seconds))
        return await original(key, value, ttl_seconds=ttl_seconds)

    store.set_json = _spy  # type: ignore[method-assign]
    await builder.build(*_inputs(), generated_at=_FIXED_AT)
    assert len(seen) == 1
    key, value, ttl = seen[0]
    assert key.startswith("bulletin_polish:")
    assert value == {"use_template": True, "reason": "RuntimeError: boom"}
    # Negative entries expire after 15 minutes; successful polishes keep 6h.
    assert ttl == POLISH_FALLBACK_CACHE_TTL_SECONDS == 15 * 60
    assert POLISH_CACHE_TTL_SECONDS == 6 * 3600


def test_validate_polished_bulletin_rules():
    tkh, ten = (_body(t) for t in _templates())
    pkh, pen = _good_polish()
    tier = RiskTier.WARNING
    assert validate_polished_bulletin(tkh, ten, tkh, ten, tier) is None
    assert validate_polished_bulletin(pkh, pen, tkh, ten, tier) is None

    # Khmer digits and decimal commas map onto template numbers.
    assert validate_polished_bulletin(
        pkh + "\nកម្ពស់ទឹក ១៥,៥០ ម៉ែត្រ។", pen + "\nLevel 15,50 m.", tkh, ten, tier
    ) is None
    # Rounding within tolerance and a difference of template numbers (15.50 - 15.20).
    assert validate_polished_bulletin(pkh, pen + "\nAbout 15.5 m, 0.30 m over.", tkh, ten, tier) is None

    assert validate_polished_bulletin("", pen, tkh, ten, tier) == "khmer_empty"
    assert validate_polished_bulletin(pkh, "short", tkh, ten, tier) == "english_too_short"
    assert validate_polished_bulletin(pkh * 3, pen, tkh, ten, tier) == "khmer_too_long"
    assert validate_polished_bulletin("Flood warning " * 5, pen, tkh, ten, tier) == (
        "khmer_missing_khmer_script"
    )
    assert validate_polished_bulletin(
        pkh, pen + "\nSee https://evil.example/x", tkh, ten, tier
    ) == "english_unknown_url"
    # Brand name is allowed in Khmer; threshold phrases are not tier changes.
    assert validate_polished_bulletin(pkh + " Mekong Pulse", pen, tkh, ten, tier) is None
    assert validate_polished_bulletin(
        pkh, pen + "\nThe river is above the warning level.", tkh, ten, tier
    ) is None
    assert validate_polished_bulletin(
        pkh, pen.replace("Flood Warning", "Flood Notice"), tkh, ten, tier
    ) == "english_tier_missing"


async def test_polish_success_cache_keeps_six_hour_ttl():
    store = InMemoryStateStore()
    pkh, pen = _good_polish()
    builder = BulletinBuilder(_FakeText(_json(pkh, pen)), state_store=store)
    seen: list[tuple[dict, int | None]] = []
    original = store.set_json

    async def _spy(key, value, ttl_seconds=None):
        seen.append((value, ttl_seconds))
        return await original(key, value, ttl_seconds=ttl_seconds)

    store.set_json = _spy  # type: ignore[method-assign]
    await builder.build(*_inputs(), generated_at=_FIXED_AT)
    assert len(seen) == 1
    value, ttl = seen[0]
    assert "khmer" in value and "use_template" not in value
    assert ttl == POLISH_CACHE_TTL_SECONDS


# ---- R6-1: polish modes, structured Gemini config, success logging -------


class _JsonModeFakeText(_FakeText):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.json_modes: list[bool] = []

    async def generate(self, prompt: str, *, json_mode: bool = False) -> str:
        self.json_modes.append(json_mode)
        return await super().generate(prompt)


async def test_polish_auto_requests_json_mode_and_logs_ok(caplog):
    pkh, pen = _good_polish()
    fake = _JsonModeFakeText(_json(pkh, pen))
    with caplog.at_level(logging.INFO, logger="mekongpulse.bulletin"):
        kh, _ = await _build(fake)
    assert _KH_EXTRA in kh and fake.json_modes == [True]
    assert re.search(r"BULLETIN_POLISH_OK commune=\S+ tier=WARNING elapsed_ms=\d+", caplog.text)
    assert "BULLETIN_POLISH_FALLBACK" not in caplog.text


async def test_polish_cache_only_serves_warm_cache_and_never_calls_llm_when_cold():
    store = InMemoryStateStore()
    pkh, pen = _good_polish()
    fake = _FakeText(_json(pkh, pen))
    builder = BulletinBuilder(fake, state_store=store)

    cold = await builder.build(*_inputs(), generated_at=_FIXED_AT, polish_mode="cache_only")
    assert cold == _templates() and fake.prompts == []

    warm_source = await builder.build(*_inputs(), generated_at=_FIXED_AT)  # auto warms cache
    assert len(fake.prompts) == 1

    warm = await builder.build(*_inputs(), generated_at=_FIXED_AT, polish_mode="cache_only")
    assert warm == warm_source and _KH_EXTRA in warm[0]
    # Even force_polish never reaches Gemini in cache_only mode.
    forced = await builder.build(
        *_inputs(), force_polish=True, generated_at=_FIXED_AT, polish_mode="cache_only"
    )
    assert forced == warm_source and len(fake.prompts) == 1


async def test_polish_off_skips_cache_and_llm():
    store = InMemoryStateStore()
    pkh, pen = _good_polish()
    fake = _FakeText(_json(pkh, pen))
    builder = BulletinBuilder(fake, state_store=store)
    await builder.build(*_inputs(), generated_at=_FIXED_AT)  # warm the cache
    assert len(fake.prompts) == 1

    reads: list[str] = []
    original = store.get_json

    async def _spy(key):
        reads.append(key)
        return await original(key)

    store.get_json = _spy  # type: ignore[method-assign]
    out = await builder.build(
        *_inputs(), force_polish=True, generated_at=_FIXED_AT, polish_mode="off"
    )
    assert out == _templates() and reads == [] and len(fake.prompts) == 1


def _text_client_settings(tmp_path):
    from mekong_shared.config import Settings

    return Settings(
        _env_file=None,
        environment="development",
        data_dir=tmp_path,
        audio_dir=tmp_path / "audio",
        gemini_api_key="test-key",
        use_vertex_ai=False,
        gemini_text_model="unit-polish-model",
        gemini_fallback_models="",
    )


async def test_gemini_text_client_json_mode_sends_fast_structured_config(tmp_path):
    from types import SimpleNamespace

    from google.genai import types

    seen: list[dict] = []

    class _Models:
        def generate_content(self, *, model, contents, config=None):
            seen.append({"model": model, "config": config})
            return SimpleNamespace(text='{"khmer": "ក", "english": "a"}')

    client = GeminiTextClient(
        _text_client_settings(tmp_path), client=SimpleNamespace(models=_Models())
    )
    assert await client.generate("p", json_mode=True) == '{"khmer": "ក", "english": "a"}'
    config = seen[0]["config"]
    assert isinstance(config, types.GenerateContentConfig)
    assert config.response_mime_type == "application/json"
    assert config.max_output_tokens == 1536 and config.temperature == 0.2
    assert config.thinking_config.thinking_budget == 0

    await client.generate("p")
    assert seen[1]["config"].response_mime_type is None


async def test_gemini_text_client_retries_without_rejected_thinking_config(tmp_path):
    from types import SimpleNamespace

    configs: list = []

    class _Models:
        def generate_content(self, *, model, contents, config=None):
            configs.append(config)
            if config.thinking_config is not None:
                raise RuntimeError("400 INVALID_ARGUMENT: thinking_budget 0 is not supported")
            return SimpleNamespace(text="ok")

    client = GeminiTextClient(
        _text_client_settings(tmp_path), client=SimpleNamespace(models=_Models())
    )
    assert await client.generate("p", json_mode=True) == "ok"
    assert len(configs) == 2
    assert configs[1].thinking_config is None
    assert configs[1].response_mime_type == "application/json"


def test_khmer_threshold_phrase_does_not_trip_tier_changed_guard():
    body_kh, body_en = _templates(RiskTier.DANGER)
    with_stage = body_kh + "\n• ទឹកទន្លេលើសកម្រិតប្រុងប្រយ័ត្ន។"
    assert (
        validate_polished_bulletin(with_stage, body_en, body_kh, body_en, RiskTier.DANGER)
        is None
    )
    # A real tier downgrade without a gauge threshold context is still rejected.
    downgraded = body_kh.replace("ប្រកាសអាសន្នទឹកជំនន់", "កម្រិតប្រុងប្រយ័ត្ន")
    assert (
        validate_polished_bulletin(downgraded, body_en, body_kh, body_en, RiskTier.DANGER)
        == "khmer_tier_changed:ADVISORY"
    )


async def test_gemini_text_client_json_mode_prefers_lite_model(tmp_path):
    from types import SimpleNamespace

    from mekong_shared.config import Settings

    seen_models: list[str] = []

    class _Models:
        def generate_content(self, *, model, contents, config=None):
            seen_models.append(model)
            return SimpleNamespace(text='{"khmer": "ក", "english": "a"}')

    settings = Settings(
        _env_file=None,
        environment="development",
        data_dir=tmp_path,
        audio_dir=tmp_path / "audio",
        gemini_api_key="test-key",
        use_vertex_ai=False,
        gemini_text_model="unit-heavy-flash",
        gemini_fallback_models="unit-fast-flash-lite",
    )
    client = GeminiTextClient(settings, client=SimpleNamespace(models=_Models()))
    await client.generate("p", json_mode=True)
    await client.generate("p", json_mode=False)
    assert seen_models == ["unit-fast-flash-lite", "unit-heavy-flash"]
