"""Bilingual bulletin templates, pure-Khmer voice scripts, and Telegram HTML helpers."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from mekong_shared.agronomy import AgriDecisionEngine
from mekong_shared.bulletin import (
    BILINGUAL_SEPARATOR,
    BRAND_SPOKEN_KH,
    BRAND_WRITTEN,
    BulletinBuilder,
    GeminiTextClient,
    format_bilingual_broadcast,
    markdown_to_telegram_html,
    sanitize_khmer_tts,
)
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
