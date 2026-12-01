"""Gemini multimodal satellite second opinion: grounded inputs, strict JSON, never raises."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from mekong_shared.cache import InMemoryStateStore
from mekong_shared.config import Settings
from mekong_shared.earth_engine import (
    EarthEngineService,
    FloodThumbnails,
    SatelliteLayer,
    SatelliteStats,
)
from mekong_shared.models import CommuneRisk, FloodReason, RiskTier
from mekong_shared.pipeline import CommuneNotFound
from mekong_shared.satellite_inspector import (
    INSPECTOR_INSTRUCTION,
    SatelliteInspector,
)

COMMUNE = "080404"  # Kaoh Thum Ka (has an official polygon)
BASELINE_PNG = b"\x89PNG-baseline"
RECENT_PNG = b"\x89PNG-recent"

GOOD_VERDICT = {
    "agreement": "more_water_than_predicted",
    "observed_change_summary_en": "Large dark areas east of the river are new since the dry season.",
    "observed_change_summary_kh": "មានផ្ទៃទឹកថ្មីធំៗនៅខាងកើតទន្លេ បើធៀបនឹងរដូវប្រាំង។",
    "confidence": "medium",
    "caveats": ["Radar speckle near the river bank."],
}


def _stats(sar_date: str = "2026-11-27") -> SatelliteStats:
    return SatelliteStats(
        total_area_km2=24.5,
        flooded_area_km2=3.4,
        flooded_area_pct=13.9,
        permanent_water_km2=1.8,
        permanent_water_pct=7.3,
        total_water_pct=21.2,
        sar_scene_date=sar_date,
        sar_scene_count=2,
    )


def _ee(settings, store, *, sar_date="2026-11-27", thumbs=True, thumb_calls=None):
    def fake_compute(code, geojson, center):
        return {
            "stats": _stats(sar_date),
            "layers": [
                SatelliteLayer(
                    id="flood_extent",
                    tile_url="https://earthengine.test/tiles/{z}/{x}/{y}",
                    acquisition_date=sar_date,
                    source="Sentinel-1 SAR (COPERNICUS/S1_GRD)",
                    available=True,
                )
            ],
        }

    def fake_thumbnails(code, geojson, center):
        if thumb_calls is not None:
            thumb_calls.append(code)
        if not thumbs:
            return None
        return FloodThumbnails(
            baseline_png=BASELINE_PNG,
            recent_png=RECENT_PNG,
            baseline_label="2026-01-01 to 2026-04-15 dry-season median",
            recent_date=sar_date,
        )

    return EarthEngineService(
        settings=settings,
        state_store=store,
        compute_fn=fake_compute,
        thumbnail_fn=fake_thumbnails,
    )


def _response(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(text=text)]))]
    )


class FakeModels:
    def __init__(self, *replies) -> None:
        self._replies = list(replies)
        self.calls: list[dict] = []

    def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        reply = self._replies.pop(0) if len(self._replies) > 1 else self._replies[0]
        if isinstance(reply, BaseException):
            raise reply
        return _response(reply)


def _client(*replies) -> SimpleNamespace:
    return SimpleNamespace(models=FakeModels(*replies))


@pytest.fixture
def gemini_settings(tmp_path):
    return Settings(
        _env_file=None,
        environment="development",
        repository_backend="memory",
        audio_dir=tmp_path / "audio",
        gemini_api_key="test-key",
        use_vertex_ai=False,
        gemini_text_model="unit-vision-primary",
        gemini_fallback_models="unit-vision-secondary",
    )


async def _pipeline_with_risk(repo, make_pipeline, tier=RiskTier.NORMAL):
    pipeline = make_pipeline(repo)
    await repo.save_commune_risks(
        [
            CommuneRisk(
                commune_code=COMMUNE,
                commune_name_kh="កោះធំក",
                commune_name_en="Kaoh Thum Ka",
                province="Kandal",
                tier=tier,
                score=20,
                reason=FloodReason.NONE,
                lead_time_hours=None,
                confidence_level="medium",
                updated_at=datetime.now(timezone.utc),
            )
        ]
    )
    return pipeline


def _inspector(pipeline, settings, client, **ee_kwargs):
    pipeline.settings = settings
    store = InMemoryStateStore()
    pipeline.state_store = store
    return SatelliteInspector(pipeline, _ee(settings, store, **ee_kwargs), client=client)


async def test_sends_both_radar_images_and_numbers_and_returns_validated_opinion(
    repo, make_pipeline, gemini_settings
):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    client = _client(json.dumps(GOOD_VERDICT))
    inspector = _inspector(pipeline, gemini_settings, client)

    opinion = await inspector.inspect(COMMUNE)

    assert opinion.agreement == "more_water_than_predicted"
    assert opinion.confidence == "medium"
    assert opinion.observed_change_summary_kh == GOOD_VERDICT["observed_change_summary_kh"]
    assert opinion.caveats == GOOD_VERDICT["caveats"]
    assert opinion.official_risk_tier is RiskTier.NORMAL
    assert opinion.sar_scene_date == "2026-11-27"
    assert opinion.model == "unit-vision-primary"
    assert opinion.cached is False

    call = client.models.calls[0]
    assert call["model"] == "unit-vision-primary"
    assert call["config"]["system_instruction"] == INSPECTOR_INSTRUCTION
    assert call["config"]["response_mime_type"] == "application/json"
    parts = call["contents"][0]["parts"]
    images = [p["inline_data"] for p in parts if "inline_data" in p]
    assert images == [
        {"mime_type": "image/png", "data": BASELINE_PNG},
        {"mime_type": "image/png", "data": RECENT_PNG},
    ]
    prompt = "\n".join(p["text"] for p in parts if "text" in p)
    assert "NORMAL" in prompt
    assert "13.9%" in prompt and "3.4 km²" in prompt and "7.3%" in prompt
    assert "2026-11-27" in prompt and "dry-season median" in prompt

    # Second opinion only: the stored official tier is untouched.
    stored = await repo.get_commune_risk(COMMUNE)
    assert stored is not None and stored.tier is RiskTier.NORMAL


async def test_caches_by_commune_and_image_date(repo, make_pipeline, gemini_settings):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    client = _client(json.dumps(GOOD_VERDICT))
    thumb_calls: list[str] = []
    inspector = _inspector(pipeline, gemini_settings, client, thumb_calls=thumb_calls)

    first = await inspector.inspect(COMMUNE)
    second = await inspector.inspect(COMMUNE)

    assert first.cached is False and second.cached is True
    assert second.agreement == first.agreement
    assert len(client.models.calls) == 1
    assert thumb_calls == [COMMUNE]


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        json.dumps({**GOOD_VERDICT, "agreement": "maybe"}),
        json.dumps({**GOOD_VERDICT, "confidence": "certain"}),
        json.dumps({**GOOD_VERDICT, "observed_change_summary_kh": "English only text"}),
        json.dumps({key: v for key, v in GOOD_VERDICT.items() if key != "observed_change_summary_en"}),
        json.dumps(["a", "list"]),
    ],
)
async def test_invalid_model_output_degrades_to_inconclusive_and_is_not_cached(
    repo, make_pipeline, gemini_settings, reply
):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    client = _client(reply)
    inspector = _inspector(pipeline, gemini_settings, client)

    first = await inspector.inspect(COMMUNE)
    second = await inspector.inspect(COMMUNE)

    assert first.agreement == "inconclusive"
    assert first.model is None
    assert first.observed_change_summary_en and first.observed_change_summary_kh
    assert first.official_risk_tier is RiskTier.NORMAL
    assert second.cached is False
    assert len(client.models.calls) == 2  # failures are retried, never cached


async def test_accepts_fenced_json(repo, make_pipeline, gemini_settings):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    client = _client(f"```json\n{json.dumps(GOOD_VERDICT)}\n```")
    inspector = _inspector(pipeline, gemini_settings, client)

    opinion = await inspector.inspect(COMMUNE)

    assert opinion.agreement == "more_water_than_predicted"


async def test_provider_error_never_raises(repo, make_pipeline, gemini_settings):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    client = _client(ValueError("safety block"))
    inspector = _inspector(pipeline, gemini_settings, client)

    opinion = await inspector.inspect(COMMUNE)

    assert opinion.agreement == "inconclusive"
    assert any("ValueError" in caveat for caveat in opinion.caveats)


async def test_quota_rotates_to_the_next_vision_model(repo, make_pipeline, gemini_settings):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    client = _client(RuntimeError("429 RESOURCE_EXHAUSTED"), json.dumps(GOOD_VERDICT))
    inspector = _inspector(pipeline, gemini_settings, client)

    opinion = await inspector.inspect(COMMUNE)

    assert [call["model"] for call in client.models.calls] == [
        "unit-vision-primary",
        "unit-vision-secondary",
    ]
    assert opinion.model == "unit-vision-secondary"
    assert opinion.agreement == "more_water_than_predicted"


async def test_missing_thumbnails_skip_gemini(repo, make_pipeline, gemini_settings):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    client = _client(json.dumps(GOOD_VERDICT))
    inspector = _inspector(pipeline, gemini_settings, client, thumbs=False)

    opinion = await inspector.inspect(COMMUNE)

    assert opinion.agreement == "inconclusive"
    assert client.models.calls == []


async def test_missing_gemini_configuration_skips_the_call(repo, make_pipeline, gemini_settings):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    client = _client(json.dumps(GOOD_VERDICT))
    settings = gemini_settings.model_copy(update={"gemini_api_key": None})
    inspector = _inspector(pipeline, settings, client)

    opinion = await inspector.inspect(COMMUNE)

    assert opinion.agreement == "inconclusive"
    assert client.models.calls == []


async def test_unconfigured_earth_engine_is_inconclusive(
    repo, make_pipeline, gemini_settings, monkeypatch
):
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("GCP_PROJECT", raising=False)
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    pipeline.settings = gemini_settings
    client = _client(json.dumps(GOOD_VERDICT))
    inspector = SatelliteInspector(
        pipeline, EarthEngineService(settings=gemini_settings), client=client
    )

    opinion = await inspector.inspect(COMMUNE)

    assert opinion.agreement == "inconclusive"
    assert opinion.sar_scene_date is None
    assert client.models.calls == []


async def test_missing_official_risk_is_inconclusive(repo, make_pipeline, gemini_settings):
    pipeline = make_pipeline(repo)  # no stored risk rows
    client = _client(json.dumps(GOOD_VERDICT))
    inspector = _inspector(pipeline, gemini_settings, client)

    opinion = await inspector.inspect(COMMUNE)

    assert opinion.agreement == "inconclusive"
    assert opinion.official_risk_tier is None
    assert client.models.calls == []


async def test_unknown_commune_raises_not_found(repo, make_pipeline, gemini_settings):
    pipeline = make_pipeline(repo)
    inspector = _inspector(pipeline, gemini_settings, _client("{}"))

    with pytest.raises(CommuneNotFound):
        await inspector.inspect("999999")


def test_instruction_constrains_the_model_to_a_second_opinion():
    text = INSPECTOR_INSTRUCTION
    assert "never" in text.lower() and "official risk" in text.lower()
    for value in (
        "consistent",
        "more_water_than_predicted",
        "less_water_than_predicted",
        "inconclusive",
        "observed_change_summary_en",
        "observed_change_summary_kh",
        "caveats",
    ):
        assert value in text


# --- officer agent tool -------------------------------------------------------


def test_inspect_satellite_is_declared_for_the_agent():
    from mekong_shared.adk_tools import FUNCTION_DECLARATIONS, TOOL_DESCRIPTIONS

    decl = next(d for d in FUNCTION_DECLARATIONS if d["name"] == "inspect_satellite")
    assert decl["parameters"]["required"] == ["commune_code"]
    assert "second opinion" in TOOL_DESCRIPTIONS["inspect_satellite"].lower()


async def test_agent_tool_returns_the_opinion_and_is_traced(
    repo, make_pipeline, gemini_settings
):
    from mekong_shared.adk_agent import ScriptedLLM, StepResult, answer_detailed
    from mekong_shared.adk_tools import AdvisorToolContext, AdvisorTools

    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    inspector = _inspector(pipeline, gemini_settings, _client(json.dumps(GOOD_VERDICT)))
    tools = AdvisorTools(AdvisorToolContext(pipeline, satellite_inspector=inspector))
    scripted = ScriptedLLM(
        [
            StepResult(calls=[("inspect_satellite", {"commune_code": COMMUNE})]),
            StepResult(text="Radar shows more water than the NORMAL tier implies."),
        ]
    )

    outcome = await answer_detailed(
        tools,
        [],
        "Does the radar agree with the forecast for Kaoh Thum Ka?",
        gemini_settings,
        llm=scripted,
    )

    call = outcome.calls[0]
    assert call.name == "inspect_satellite" and call.status == "ok"
    assert call.args == {"commune_code": COMMUNE}
    assert call.summary.startswith("agreement=more_water_than_predicted")
    response = scripted.contents_seen[1][-1]["parts"][0]["function_response"]["response"]
    assert response["official_risk_tier"] == "NORMAL"
    assert "never changes the official risk tier" in response["note"]


async def test_agent_tool_unknown_commune_returns_error(repo, make_pipeline, gemini_settings):
    from mekong_shared.adk_tools import AdvisorToolContext, AdvisorTools

    pipeline = make_pipeline(repo)
    inspector = _inspector(pipeline, gemini_settings, _client("{}"))
    tools = AdvisorTools(AdvisorToolContext(pipeline, satellite_inspector=inspector))

    result = await tools.inspect_satellite("999999")

    assert "error" in result
