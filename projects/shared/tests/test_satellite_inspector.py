"""Gemini multimodal satellite second opinion: grounded inputs, strict JSON, never raises."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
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
    SEASONAL_RECESSION_NOTE,
    SatelliteInspector,
    reconcile_blind_verdict,
)

COMMUNE = "080404"  # Kaoh Thum Ka (has an official polygon)
BASELINE_PNG = b"\x89PNG-baseline"
RECENT_PNG = b"\x89PNG-recent"

GOOD_VERDICT = {
    "visual_flood_extent": "widespread",
    "estimated_new_water_band": "10-25%",
    "visual_change_quadrants": ["east", "southeast"],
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


def _ee(
    settings, store, *, sar_date="2026-10-27", thumbs=True, thumb_calls=None, as_of_calls=None
):
    def fake_compute(code, geojson, center, as_of=None):
        if as_of_calls is not None:
            as_of_calls.append(("compute", as_of))
        if as_of is not None:
            sar_date = as_of.date().isoformat()
        else:
            sar_date = default_date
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

    default_date = sar_date

    def fake_thumbnails(code, geojson, center, as_of=None):
        if as_of_calls is not None:
            as_of_calls.append(("thumbs", as_of))
        sar_date = as_of.date().isoformat() if as_of is not None else default_date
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
    assert opinion.sar_scene_date == "2026-10-27"
    assert opinion.model == "unit-vision-primary"
    assert opinion.cached is False
    assert opinion.blind_mode is True and opinion.seasonal_recession is False
    assert opinion.visual_flood_extent == "widespread"
    assert opinion.estimated_new_water_band == "10-25%"
    assert opinion.visual_change_quadrants == ["east", "southeast"]

    call = client.models.calls[0]
    assert call["model"] == "unit-vision-primary"
    assert call["config"]["system_instruction"] == INSPECTOR_INSTRUCTION
    assert call["config"]["response_mime_type"] == "application/json"
    assert call["config"]["temperature"] == 0.0
    parts = call["contents"][0]["parts"]
    images = [p["inline_data"] for p in parts if "inline_data" in p]
    assert images == [
        {"mime_type": "image/png", "data": BASELINE_PNG},
        {"mime_type": "image/png", "data": RECENT_PNG},
    ]
    prompt = "\n".join(p["text"] for p in parts if "text" in p)
    # Blind invariant: no tier, reason, lead time, or Earth Engine flood numbers.
    for leaked in ("NORMAL", "DANGER", "ADVISORY", "WARNING", "13.9%", "3.4 km", "lead time"):
        assert leaked not in prompt, leaked
    assert "Kaoh Thum Ka (080404)" in prompt and "Kandal" in prompt
    assert "24.5 km²" in prompt
    assert "2026-10-27" in prompt and "dry-season median" in prompt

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
        json.dumps({**GOOD_VERDICT, "visual_flood_extent": "maybe"}),
        json.dumps({**GOOD_VERDICT, "estimated_new_water_band": "half"}),
        json.dumps({**GOOD_VERDICT, "visual_change_quadrants": ["n", "s", "e", "w"]}),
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
    assert "NOT told the official risk level" in text
    for tier in ("NORMAL", "ADVISORY", "WARNING", "DANGER", "more_water_than_predicted"):
        assert tier not in text
    for value in (
        "visual_flood_extent",
        "estimated_new_water_band",
        "visual_change_quadrants",
        "inconclusive",
        "observed_change_summary_en",
        "observed_change_summary_kh",
        "caveats",
    ):
        assert value in text


# --- stage 2: deterministic reconciliation -------------------------------------


@pytest.mark.parametrize(
    ("extent", "tier", "kwargs", "expected"),
    [
        ("inconclusive", RiskTier.DANGER, {}, ("inconclusive", False, None)),
        ("inconclusive", RiskTier.NORMAL, {"scene_month": 12}, ("inconclusive", False, None)),
        ("moderate", RiskTier.NORMAL, {}, ("more_water_than_predicted", False, None)),
        ("widespread", RiskTier.ADVISORY, {"scene_month": 9}, ("more_water_than_predicted", False, None)),
        ("none", RiskTier.WARNING, {}, ("less_water_than_predicted", False, None)),
        ("none", RiskTier.DANGER, {"scene_month": 12}, ("less_water_than_predicted", False, None)),
        ("localized", RiskTier.NORMAL, {}, ("consistent", False, None)),
        ("widespread", RiskTier.DANGER, {}, ("consistent", False, None)),
        ("none", RiskTier.NORMAL, {}, ("consistent", False, None)),
        # Nov-Jan recession with a non-rising (or unknown) gauge is withheld.
        ("widespread", RiskTier.NORMAL, {"scene_month": 12}, ("inconclusive", True, SEASONAL_RECESSION_NOTE)),
        ("moderate", RiskTier.ADVISORY, {"scene_month": 1, "station_rate": 0.0}, ("inconclusive", True, SEASONAL_RECESSION_NOTE)),
        ("moderate", RiskTier.NORMAL, {"scene_month": 11, "station_rate": -0.02}, ("inconclusive", True, SEASONAL_RECESSION_NOTE)),
        # A rising gauge in the recession window still flags the mismatch.
        ("moderate", RiskTier.NORMAL, {"scene_month": 12, "station_rate": 0.03}, ("more_water_than_predicted", False, None)),
        # Recession only applies to low tiers.
        ("widespread", RiskTier.WARNING, {"scene_month": 12}, ("consistent", False, None)),
    ],
)
def test_reconcile_blind_verdict_branches(extent, tier, kwargs, expected):
    assert reconcile_blind_verdict(extent, tier, **kwargs) == expected


async def test_december_scene_is_withheld_as_seasonal_recession(
    repo, make_pipeline, gemini_settings
):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    inspector = _inspector(
        pipeline, gemini_settings, _client(json.dumps(GOOD_VERDICT)), sar_date="2026-12-01"
    )

    opinion = await inspector.inspect(COMMUNE)

    assert opinion.agreement == "inconclusive"
    assert opinion.seasonal_recession is True
    assert opinion.caveats[0] == SEASONAL_RECESSION_NOTE
    assert opinion.visual_flood_extent == "widespread"
    assert opinion.model == "unit-vision-primary"


async def test_cached_blind_verdict_is_reconciled_against_the_current_tier(
    repo, make_pipeline, gemini_settings
):
    pipeline = await _pipeline_with_risk(repo, make_pipeline)
    client = _client(json.dumps(GOOD_VERDICT))
    inspector = _inspector(pipeline, gemini_settings, client)

    first = await inspector.inspect(COMMUNE)
    stored = await repo.get_commune_risk(COMMUNE)
    await repo.save_commune_risks([stored.model_copy(update={"tier": RiskTier.DANGER})])
    second = await inspector.inspect(COMMUNE)

    assert first.agreement == "more_water_than_predicted"
    assert second.cached is True
    assert second.official_risk_tier is RiskTier.DANGER
    assert second.agreement == "consistent"
    assert len(client.models.calls) == 1  # the tier-free verdict is reused
    assert await pipeline.state_store.get_json(f"gemini_sat_blind:v3:{COMMUNE}:2026-10-27")


async def test_sends_third_rgb_composite_image_when_available(
    repo, make_pipeline, gemini_settings
):
    pipeline = await _pipeline_with_risk(repo, make_pipeline, tier=RiskTier.DANGER)
    client = _client(json.dumps(GOOD_VERDICT))
    pipeline.settings = gemini_settings
    store = InMemoryStateStore()
    pipeline.state_store = store
    composite_png = b"\x89PNG-rgb-composite"
    ee = EarthEngineService(
        settings=gemini_settings,
        state_store=store,
        compute_fn=lambda code, geojson, center, as_of=None: {
            "stats": _stats("2026-08-23"),
            "layers": [
                SatelliteLayer(
                    id="flood_extent",
                    tile_url="https://earthengine.test/tiles/{z}/{x}/{y}",
                    acquisition_date="2026-08-23",
                    source="Sentinel-1 SAR (COPERNICUS/S1_GRD)",
                    available=True,
                )
            ],
        },
        thumbnail_fn=lambda code, geojson, center, as_of=None: FloodThumbnails(
            baseline_png=BASELINE_PNG,
            recent_png=RECENT_PNG,
            change_composite_png=composite_png,
            baseline_label="2026-01-01 to 2026-04-15 dry-season median",
            recent_date="2026-08-23",
        ),
    )
    inspector = SatelliteInspector(pipeline, ee, client=client)

    opinion = await inspector.inspect(COMMUNE)

    assert opinion.agreement == "consistent"
    parts = client.models.calls[0]["contents"][0]["parts"]
    images = [p["inline_data"] for p in parts if "inline_data" in p]
    assert images == [
        {"mime_type": "image/png", "data": BASELINE_PNG},
        {"mime_type": "image/png", "data": RECENT_PNG},
        {"mime_type": "image/png", "data": composite_png},
    ]
    prompt = "\n".join(p["text"] for p in parts if "text" in p)
    assert "DANGER" not in prompt and "13.9%" not in prompt
    assert "RGB change composite" in prompt


async def test_scene_date_and_replay_tier_replay_a_historical_pass(
    repo, make_pipeline, gemini_settings
):
    pipeline = make_pipeline(repo)  # replay needs no stored risk row
    as_of_calls: list = []
    client = _client(json.dumps({**GOOD_VERDICT, "visual_flood_extent": "none"}))
    inspector = _inspector(pipeline, gemini_settings, client, as_of_calls=as_of_calls)

    opinion = await inspector.inspect(
        COMMUNE, scene_date=date(2024, 9, 20), replay_tier=RiskTier.DANGER
    )

    as_of = datetime(2024, 9, 20, tzinfo=timezone.utc)
    assert as_of_calls == [("compute", as_of), ("thumbs", as_of)]
    assert opinion.sar_scene_date == "2024-09-20"
    assert opinion.official_risk_tier is RiskTier.DANGER
    assert opinion.agreement == "less_water_than_predicted"
    prompt = "\n".join(p["text"] for p in client.models.calls[0]["contents"][0]["parts"] if "text" in p)
    assert "DANGER" not in prompt and "2024-09-20" in prompt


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
