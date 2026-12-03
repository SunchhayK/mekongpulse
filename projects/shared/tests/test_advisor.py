"""AC-04: advisor ReAct loop calls the tools with grounded data.

The loop is engine-agnostic; tests drive it with a ScriptedLLM, reproducing the
AC-04 scenario: agronomist asks about rising water at harvest time, the agent
calls `get_station_telemetry` and `evaluate_crop_directive` (crop_stage
RIPENING) and composes a reply from the tool results.
"""

from __future__ import annotations

import sys
import types
from datetime import datetime, timezone

import pytest

from mekong_shared.adk_agent import (
    AdvisorUnavailable,
    ScriptedLLM,
    StepResult,
    answer,
    answer_detailed,
    run_react,
)
from mekong_shared.adk_tools import AdvisorToolContext, AdvisorTools
from mekong_shared.digest import build_digest
from mekong_shared.models import (
    CommuneRisk,
    FloodReason,
    RiskTier,
    StationSnapshot,
    WeatherSnapshot,
)
from mekong_shared.stations import load_stations

from support import healthy_handlers

COMMUNE = "140601"  # Angkor Angk, Peam Chor district (Prey Veng)


def _snapshot(station_id: str, level: float, alarm: float, flood: float) -> StationSnapshot:
    return StationSnapshot(
        station_id=station_id,
        name=f"Station {station_id}",
        river="Test",
        level_m=level,
        alarm_stage_m=alarm,
        flood_stage_m=flood,
        rate_of_rise_m_per_hr=0.0,
        recorded_at=datetime.now(timezone.utc),
    )


@pytest.fixture
async def advisor_tools(repo, settings, make_pipeline, gazetteer):
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    # Warning-level readings everywhere so tier is deterministic for any commune.
    for cfg in stations.values():
        await repo.save_observation(
            _snapshot(cfg.id, cfg.alarm_stage_m + 0.3, cfg.alarm_stage_m, cfg.flood_stage_m)
        )
    commune = gazetteer.get(COMMUNE)
    await repo.save_weather(
        WeatherSnapshot(
            province_code=commune.province_code or "14",
            latitude=commune.lat or 11.5,
            longitude=commune.lng or 105.3,
            precipitation_48h_mm=0.0,
            precipitation_7d_mm=0.0,
            max_rain_24h_mm=0.0,
            soil_moisture_pct=50.0,
            fetched_at=datetime.now(timezone.utc),
        )
    )
    pipeline = make_pipeline(repo, healthy_handlers())
    return AdvisorTools(AdvisorToolContext(pipeline))


async def test_react_preserves_raw_model_parts_for_vertex_thought_signatures(advisor_tools):
    marker = {
        "function_call": {"name": "get_station_telemetry", "args": {"station_id": "019802"}},
        "thought_signature": b"signature",
    }
    scripted = ScriptedLLM(
        [
            StepResult(calls=[("get_station_telemetry", {"station_id": "019802"})], parts=[marker]),
            StepResult(text="done"),
        ]
    )
    reply = await run_react(advisor_tools, [], "status?", scripted)

    assert reply == "done"
    # The model turn must reuse the original parts (signature included), not a
    # reconstructed function_call-only part.
    assert scripted.contents_seen[1][-2] == {"role": "model", "parts": [marker]}


async def test_ac04_scripted_agent_calls_tools_and_reasons(advisor_tools):
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[
                    ("get_station_telemetry", {"station_id": "019802"}),
                    ("evaluate_crop_directive", {"commune_id": COMMUNE, "crop_stage": "RIPENING"}),
                ]
            ),
            StepResult(
                text=(
                    "Kompong Cham is at 15.5m (alarm 15.2m). With ripening rice and a WARNING "
                    "tier, accelerate harvest immediately — the Bassac pulse reaches Peam Chor "
                    "within 24 hours."
                )
            ),
        ]
    )
    reply = await run_react(
        advisor_tools,
        [],
        "If the water rises 25cm tonight at Peam Chor, should I harvest my ripening rice?",
        scripted,
    )
    assert "harvest" in reply.lower()

    # The second LLM turn must carry grounded function responses.
    second_turn = scripted.contents_seen[1]
    responses = {
        part["function_response"]["name"]: part["function_response"]["response"]
        for content in second_turn
        if content.get("role") == "user"
        for part in content["parts"]
        if "function_response" in part
    }
    assert responses["get_station_telemetry"]["water_level_m"] == 15.5
    assert responses["get_station_telemetry"]["alarm_stage_m"] == 15.2
    directive = responses["evaluate_crop_directive"]
    assert directive["risk_tier"] in {"WARNING", "DANGER"}
    assert directive["primary_directive"] == "EMERGENCY_HARVEST_ACCELERATION"
    # flat river in the fixture => no arrival estimate; field must still be present
    assert "lead_time_hours" in directive


async def test_tool_errors_are_returned_to_the_model(advisor_tools):
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[
                    ("get_station_telemetry", {"station_id": "999999"}),
                    ("evaluate_crop_directive", {"commune_id": COMMUNE, "crop_stage": "HARVEST"}),
                ]
            ),
            StepResult(text="I could not find that station or stage."),
        ]
    )
    await run_react(advisor_tools, [], "check station 999999", scripted)
    responses = {
        part["function_response"]["name"]: part["function_response"]["response"]
        for content in scripted.contents_seen[1]
        if content.get("role") == "user"
        for part in content["parts"]
        if "function_response" in part
    }
    assert "error" in responses["get_station_telemetry"]
    assert responses["get_station_telemetry"]["known_stations"]
    assert "error" in responses["evaluate_crop_directive"]


async def test_resolve_tool_rejects_vietnam_location(advisor_tools):
    result = await advisor_tools.resolve_commune_by_location(14.058, 108.277)
    assert "error" in result and "Cambodia" in result["error"]


async def test_resolve_tool_maps_demo_point(advisor_tools):
    result = await advisor_tools.resolve_commune_by_location(11.266, 105.033)
    assert result["commune_code"] == "081001"
    assert result["method"] == "polygon"


async def test_search_tool_transliteration(advisor_tools):
    result = await advisor_tools.search_commune("Koh Thom")
    codes = {r["commune_code"] for r in result["results"]}
    assert {"080404", "080405"} & codes


async def test_telemetry_tool_marks_estimated_readings(repo, settings, make_pipeline, gazetteer):
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    estimated = _snapshot("019802", 15.5, 15.2, 16.2).model_copy(
        update={"is_stale_fallback": True, "source": "fallback", "fallback_offset_m": -0.25}
    )
    await repo.save_observation(estimated)
    tools = AdvisorTools(AdvisorToolContext(make_pipeline(repo, healthy_handlers())))
    result = await tools.get_station_telemetry("019802")
    assert result["estimated"] is True
    assert result["source"] == "fallback"
    assert result["water_level_m"] == 15.5


async def test_answer_without_gemini_key_raises(advisor_tools, settings):
    with pytest.raises(AdvisorUnavailable):
        await answer(advisor_tools, [], "hello", settings)


# --- agentic officer assistant: evidence, drafting, actions -------------------


def _risk(
    code: str,
    name_kh: str,
    name_en: str,
    province: str,
    tier: RiskTier,
    score: int,
    lead_time_hours: int | None = None,
) -> CommuneRisk:
    return CommuneRisk(
        commune_code=code,
        commune_name_kh=name_kh,
        commune_name_en=name_en,
        province=province,
        tier=tier,
        score=score,
        reason=FloodReason.RIVER_PULSE,
        lead_time_hours=lead_time_hours,
        updated_at=datetime.now(timezone.utc),
    )


async def test_get_commune_evidence_tolerates_missing_module(advisor_tools, monkeypatch):
    # `mekong_shared.evidence` is optional at runtime (concurrent workstream).
    monkeypatch.setitem(sys.modules, "mekong_shared.evidence", None)
    result = await advisor_tools.get_commune_evidence(COMMUNE)
    assert "error" in result


async def test_get_commune_evidence_passes_through_payload(advisor_tools, monkeypatch):
    module = types.ModuleType("mekong_shared.evidence")

    async def build_evidence(pipeline, commune_code):  # mirrors the real contract
        return {
            "commune_code": commune_code,
            "confidence": 0.82,
            "freshness": "fresh",
            "qc": {"passed": True},
            "chain": [],
        }

    module.build_evidence = build_evidence
    monkeypatch.setitem(sys.modules, "mekong_shared.evidence", module)
    result = await advisor_tools.get_commune_evidence(COMMUNE)
    assert result["commune_code"] == COMMUNE
    assert result["confidence"] == 0.82


async def test_get_commune_evidence_surfaces_builder_failures(advisor_tools, monkeypatch):
    module = types.ModuleType("mekong_shared.evidence")

    async def build_evidence(pipeline, commune_code):
        raise RuntimeError("no qc rows")

    module.build_evidence = build_evidence
    monkeypatch.setitem(sys.modules, "mekong_shared.evidence", module)
    result = await advisor_tools.get_commune_evidence(COMMUNE)
    assert "no qc rows" in result["error"]


async def test_draft_status_update_uses_stored_risk_rows(advisor_tools, repo, settings):
    await repo.save_commune_risks(
        [_risk(COMMUNE, "អង្គរអង្គ", "Angkor Angk", "Prey Veng", RiskTier.WARNING, 72, 12)]
    )
    result = await advisor_tools.draft_status_update([COMMUNE, "999999"])

    for text in (result["khmer"], result["english"]):
        assert settings.web_base_url in text
        assert f"commune?code={COMMUNE}" in text
        assert "Mekong Pulse (មេគង្គភលស៍)" in text
        assert "999999" in text  # unknown commune -> explicit error entry
    assert "Angkor Angk" in result["english"]
    assert "water may arrive in ~12h" in result["english"]
    assert "No stored risk data for commune 999999" in result["english"]
    assert "មិនមានទិន្នន័យហានិភ័យសម្រាប់ឃុំ 999999" in result["khmer"]
    assert "ព្រមាន" in result["khmer"]
    assert "ប្រហែល 12 ម៉ោងទៀត" in result["khmer"]

    # Single-commune draft produces full structured action-first bulletin + deeplink
    single = await advisor_tools.draft_status_update([COMMUNE])
    assert f"{settings.web_base_url.rstrip('/')}/km/commune?code={COMMUNE}" in single["khmer"]
    assert f"{settings.web_base_url.rstrip('/')}/en/commune?code={COMMUNE}" in single["english"]
    assert "អ្វីដែលត្រូវធ្វើឥឡូវនេះ" in single["khmer"]
    assert "What to do now" in single["english"]
    # A draft goes to everyone: stage-unknown advice, never a RIPENING harvest order.
    assert "Protect seed and inputs" in single["english"]
    assert "Emergency harvest" not in single["english"]


async def test_publish_denied_without_officer_authorization(advisor_tools):
    result = await advisor_tools.publish_to_channel([COMMUNE])
    assert result == {
        "status": "denied",
        "detail": "Officer authorization required",
        "detail_kh": "ទាមទារការអនុញ្ញាតពីមន្ត្រីមានសមត្ថកិច្ច",
    }


async def test_publish_unavailable_without_publisher(repo, make_pipeline):
    context = AdvisorToolContext(make_pipeline(repo), authorized=True)
    result = await AdvisorTools(context).publish_to_channel([COMMUNE])
    assert result == {"status": "unavailable"}


async def _authorized_tools(repo, make_pipeline, publisher) -> AdvisorTools:
    await repo.save_commune_risks(
        [_risk(COMMUNE, "អង្គរអង្គ", "Angkor Angk", "Prey Veng", RiskTier.WARNING, 72, 12)]
    )
    context = AdvisorToolContext(make_pipeline(repo), authorized=True, publisher=publisher)
    return AdvisorTools(context)


async def test_publish_posts_only_the_deterministic_draft(repo, make_pipeline):
    """The channel receives exactly draft_status_update's text, never model prose."""
    from mekong_shared.adk_tools import TELEGRAM_MESSAGE_LIMIT
    from mekong_shared.bulletin import format_bilingual_broadcast

    sent: list[str] = []

    async def fake_publisher(text: str) -> dict:
        sent.append(text)
        return {"message_id": 7}

    tools = await _authorized_tools(repo, make_pipeline, fake_publisher)
    result = await tools.publish_to_channel([COMMUNE])
    draft = await tools.draft_status_update([COMMUNE])

    assert result == {"status": "posted", "commune_ids": [COMMUNE]}
    assert sent == [
        format_bilingual_broadcast(
            draft["khmer"], draft["english"], limit=TELEGRAM_MESSAGE_LIMIT
        )
    ]


async def test_publish_rejects_model_free_text(repo, make_pipeline):
    """Free-text args (old khmer_text contract) never reach the channel."""
    sent: list[str] = []

    async def fake_publisher(text: str) -> dict:
        sent.append(text)
        return {"message_id": 7}

    tools = await _authorized_tools(repo, make_pipeline, fake_publisher)
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[("publish_to_channel", {"khmer_text": "ទឹកជំនន់ធំ! ជម្លៀសឥឡូវ"})]
            ),
            StepResult(text="done"),
        ]
    )
    await run_react(tools, [], "publish", scripted)
    assert sent == []
    from mekong_shared.adk_tools import FUNCTION_DECLARATIONS

    decl = next(d for d in FUNCTION_DECLARATIONS if d["name"] == "publish_to_channel")
    assert set(decl["parameters"]["properties"]) == {"commune_ids"}


async def test_publish_refuses_communes_without_stored_risk(repo, make_pipeline):
    sent: list[str] = []

    async def fake_publisher(text: str) -> dict:
        sent.append(text)
        return {"message_id": 7}

    tools = await _authorized_tools(repo, make_pipeline, fake_publisher)
    result = await tools.publish_to_channel([COMMUNE, "999999"])
    assert result["status"] == "error"
    assert "999999" in result["detail"]
    assert sent == []
    empty = await tools.publish_to_channel([])
    assert empty["status"] == "error"
    assert sent == []


async def test_publish_surfaces_publisher_failures(repo, make_pipeline):
    async def broken_publisher(text: str) -> dict:
        raise RuntimeError("telegram down")

    tools = await _authorized_tools(repo, make_pipeline, broken_publisher)
    result = await tools.publish_to_channel([COMMUNE])
    assert result["status"] == "error"
    assert "telegram down" in result["detail"]


async def test_answer_detailed_traces_ok_tool_calls(advisor_tools, settings):
    scripted = ScriptedLLM(
        [
            StepResult(calls=[("get_station_telemetry", {"station_id": "019802"})]),
            StepResult(text="Kompong Cham is at 15.5m."),
        ]
    )
    outcome = await answer_detailed(advisor_tools, [], "river level?", settings, llm=scripted)

    assert outcome.text == "Kompong Cham is at 15.5m."
    assert len(outcome.calls) == 1
    call = outcome.calls[0]
    assert call.name == "get_station_telemetry"
    assert call.args == {"station_id": "019802"}
    assert call.status == "ok"
    assert "water_level_m=15.5" in call.summary


async def test_answer_detailed_recovers_from_malformed_tool_calls(advisor_tools, settings):
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[
                    ("does_not_exist", {}),
                    ("get_station_telemetry", {"bogus_argument": 1}),
                ]
            ),
            StepResult(text="Recovered after the bad calls."),
        ]
    )
    outcome = await answer_detailed(advisor_tools, [], "status?", settings, llm=scripted)

    assert outcome.text == "Recovered after the bad calls."
    assert [call.name for call in outcome.calls] == ["get_station_telemetry"]
    assert outcome.calls[0].status == "error"
    responses = {
        part["function_response"]["name"]: part["function_response"]["response"]
        for content in scripted.contents_seen[1]
        if content.get("role") == "user"
        for part in content["parts"]
        if "function_response" in part
    }
    assert "error" in responses["does_not_exist"]
    assert "error" in responses["get_station_telemetry"]


# --- grounding guard: risk claims must match this turn's tool results ----------


async def _seed_official_row(repo) -> None:
    await repo.save_commune_risks(
        [_risk(COMMUNE, "អង្គរអង្គ", "Angkor Angk", "Prey Veng", RiskTier.WARNING, 72, 12)]
    )


async def test_guard_replaces_risk_claim_made_without_tools(advisor_tools, repo, settings):
    await _seed_official_row(repo)
    scripted = ScriptedLLM([StepResult(text="Angkor Angk is NORMAL, the river is at 3.2 m.")])
    outcome = await answer_detailed(
        advisor_tools, [], "is it safe?", settings, llm=scripted, commune_code=COMMUNE
    )

    assert outcome.guard_fired is True
    assert outcome.guard_reason == "risk claim without a risk tool call"
    assert "NORMAL" not in outcome.text and "3.2" not in outcome.text
    assert "**Warning**" in outcome.text  # official deterministic tier line
    assert f"commune?code={COMMUNE}" in outcome.text  # deeplink
    assert "could not be verified" in outcome.text


async def test_guard_fires_when_tier_contradicts_tool_result(advisor_tools, repo, settings):
    await _seed_official_row(repo)
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[("evaluate_crop_directive", {"commune_id": COMMUNE, "crop_stage": "TILLERING"})]
            ),
            StepResult(text="Angkor Angk is NORMAL; nothing to worry about."),
        ]
    )
    outcome = await answer_detailed(advisor_tools, [], "status?", settings, llm=scripted)

    assert outcome.guard_fired is True
    assert outcome.guard_reason == "tier not found in tool results"
    assert "NORMAL" not in outcome.text
    assert "**Warning**" in outcome.text  # commune taken from the tool call


async def test_guard_fires_when_level_not_in_tool_results(advisor_tools, settings):
    scripted = ScriptedLLM(
        [
            StepResult(calls=[("get_station_telemetry", {"station_id": "019802"})]),
            StepResult(text="Kompong Cham is at 17.9 m."),
        ]
    )
    outcome = await answer_detailed(advisor_tools, [], "river level?", settings, llm=scripted)

    assert outcome.guard_fired is True
    assert outcome.guard_reason == "water level not found in tool results"
    assert "17.9" not in outcome.text


async def test_guard_passes_grounded_reply_unchanged(advisor_tools, settings):
    text = "Kompong Cham is at 15.5 m, 0.3 m above alarm stage: DANGER for Angkor Angk."
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[
                    ("get_station_telemetry", {"station_id": "019802"}),
                    ("evaluate_crop_directive", {"commune_id": COMMUNE, "crop_stage": "RIPENING"}),
                ]
            ),
            StepResult(text=text),
        ]
    )
    outcome = await answer_detailed(advisor_tools, [], "status?", settings, llm=scripted)

    assert outcome.guard_fired is False
    assert outcome.guard_reason is None
    assert outcome.text == text


async def test_guard_ignores_replies_without_risk_claims(advisor_tools, settings):
    scripted = ScriptedLLM([StepResult(text="Which commune would you like me to check?")])
    outcome = await answer_detailed(advisor_tools, [], "hello", settings, llm=scripted)
    assert outcome.guard_fired is False
    assert outcome.text == "Which commune would you like me to check?"


async def test_guard_catches_khmer_tier_claims_and_digits(advisor_tools, settings):
    scripted = ScriptedLLM([StepResult(text="ឃុំនេះមានស្ថានភាពធម្មតា ទឹកកម្ពស់ ៣.២ ម៉ែត្រ។")])
    outcome = await answer_detailed(advisor_tools, [], "សួរ", settings, llm=scripted)
    assert outcome.guard_fired is True
    assert "ស្ថានភាពធម្មតា" not in outcome.text
    assert "មិនអាចផ្ទៀងផ្ទាត់" in outcome.text  # Khmer note first


async def test_answer_string_contract_returns_guarded_text(advisor_tools, settings):
    scripted = ScriptedLLM([StepResult(text="Everything is NORMAL.")])
    text = await answer(advisor_tools, [], "status?", settings, llm=scripted)
    assert "NORMAL" not in text


# --- deterministic digest builder ---------------------------------------------


async def test_digest_summarizes_tiers_and_elevated_communes(repo, settings):
    await repo.save_commune_risks(
        [
            _risk("080404", "កោះធំ", "Koh Thom", "Kandal", RiskTier.DANGER, 95, 6),
            _risk(COMMUNE, "អង្គរអង្គ", "Angkor Angk", "Prey Veng", RiskTier.WARNING, 72, 12),
            _risk("081001", "ស្វាយជ្រំ", "Svay Chrum", "Kandal", RiskTier.ADVISORY, 45),
            _risk("080405", "សំរោង", "Samrong", "Kandal", RiskTier.NORMAL, 5),
        ]
    )
    khmer, english = await build_digest(repo, settings)

    assert settings.web_base_url in khmer
    assert settings.web_base_url in english
    assert "/km/commune?code=080404" in khmer
    assert "/en/commune?code=080404" in english
    assert "Mekong Pulse (មេគង្គភលស៍)" in khmer and "Mekong Pulse (មេគង្គភលស៍)" in english
    assert "🔴 Danger 1" in english
    assert "🟡 Advisory 1" in english
    assert "គ្រោះថ្នាក់ 1" in khmer
    # Elevated section is ordered by severity, then score; NORMAL is omitted.
    assert english.index("Koh Thom") < english.index("Angkor Angk") < english.index("Svay Chrum")
    assert "water may arrive in ~6h" in english
    assert "Samrong" not in english


async def test_digest_is_complete_with_no_stored_risks(repo, settings):
    khmer, english = await build_digest(repo, settings)

    assert "no active advisories" in english
    assert settings.web_base_url in english
    assert settings.web_base_url in khmer


async def test_digest_notes_stale_stations(repo, settings):
    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    stale = _snapshot("019802", 15.5, 15.2, 16.2).model_copy(
        update={"is_stale_fallback": True, "source": "fallback"}
    )
    await repo.save_observation(stale)

    khmer, english = await build_digest(repo, settings)

    assert "1 station(s) currently using estimated/fallback readings" in english
    assert "ស្ថានីយ៍ចំនួន 1 កំពុងប្រើទិន្នន័យប៉ាន់ស្មាន" in khmer


class _QuotaLLM:
    """LLM step that fails the way google-genai does when the daily quota is spent."""

    async def step(self, contents):
        from google.genai import errors

        raise errors.ClientError(429, {"error": {"code": 429, "message": "quota exceeded"}}, None)


class _BoomLLM:
    async def step(self, contents):
        raise RuntimeError("boom")


async def test_llm_quota_error_degrades_to_advisor_unavailable(advisor_tools, settings):
    # Live 429s must surface as AdvisorUnavailable (503 / friendly bot text), not a 500.
    with pytest.raises(AdvisorUnavailable, match="LLM provider error"):
        await answer(advisor_tools, [], "status?", settings, llm=_QuotaLLM())


async def test_non_llm_errors_still_propagate(advisor_tools, settings):
    # Only provider failures degrade; real bugs must stay visible.
    with pytest.raises(RuntimeError, match="boom"):
        await answer(advisor_tools, [], "status?", settings, llm=_BoomLLM())


def test_guard_threshold_names_with_metres_are_not_tier_claims():
    """'warning level 9.5 m' names a threshold; its metre value is still checked."""
    from mekong_shared.advisor_guard import tier_claims

    assert tier_claims("កម្រិតព្រមាន ៩.៥ ម៉ែត្រ និងកម្រិតគ្រោះថ្នាក់ 10.5 ម៉ែត្រ") == set()
    assert tier_claims("warning level 9.5 m, danger level of 10.5 m") == set()
    assert tier_claims("Prek Kdam is at DANGER, level 12.4 m") == {RiskTier.DANGER}
    assert tier_claims("ឃុំនេះស្ថិតក្នុងកម្រិតគ្រោះថ្នាក់។") == {RiskTier.DANGER}


async def test_evaluate_crop_directive_without_stage_is_stage_unknown(advisor_tools, repo):
    await repo.save_commune_risks(
        [_risk(COMMUNE, "អង្គរអង្គ", "Angkor Angk", "Prey Veng", RiskTier.WARNING, 72, 12)]
    )
    result = await advisor_tools.evaluate_crop_directive(COMMUNE)
    codes = [d["action_code"] for d in result["directives"]]
    assert "STAGE_UNKNOWN_PROTECT_AND_MONITOR" in codes
    assert not any("HARVEST" in code for code in codes)


async def test_tools_include_khmer_companion_fields(advisor_tools, repo):
    from mekong_shared.advisor_eval import check_khmer_purity

    telemetry = await advisor_tools.get_station_telemetry("020102")
    assert telemetry["station_name_kh"] == "ព្រែកក្ដាម"
    assert telemetry["source_kh"] == "ផ្ទាល់"
    assert telemetry["name"] == "Station 020102"
    assert telemetry["source"] == "live"

    directive = await advisor_tools.evaluate_crop_directive(COMMUNE, "RIPENING", "RICE")
    assert directive["risk_tier_kh"] == RiskTier(directive["risk_tier"]).label_kh
    assert directive["crop_type"] == "RICE"
    assert directive["crop_type_kh"] == "ស្រូវ"
    assert "forecast_tier_kh" in directive
    assert directive["station_name_kh"]
    assert check_khmer_purity(directive["station_name_kh"])[0]

    stored = _risk(
        COMMUNE, "អង្គរអង្គ", "Angkor Angk", "Prey Veng", RiskTier.WARNING, 72, 12
    ).model_copy(update={"station_id": "019806", "forecast_tier": RiskTier.DANGER})
    await repo.save_commune_risks([stored])

    risk = await advisor_tools.get_commune_risk(COMMUNE)
    assert risk["tier"] == "WARNING"
    assert risk["tier_kh"] == "ព្រមាន"
    assert risk["forecast_tier"] == "DANGER"
    assert risk["forecast_tier_kh"] == "គ្រោះថ្នាក់"
    assert risk["station_name_kh"] == "អ្នកលឿង"

    voice = await advisor_tools.synthesize_voice_bulletin(COMMUNE)
    assert voice["risk_tier_kh"] == RiskTier(voice["risk_tier"]).label_kh

    evidence = await advisor_tools.get_commune_evidence(COMMUNE)
    assert evidence["tier_kh"] == RiskTier(evidence["risk_tier"]).label_kh
    assert "forecast_tier_kh" in evidence
    assert evidence["station_name_kh"]
    assert check_khmer_purity(evidence["station_name_kh"])[0]


# --- what-if scenarios & harvest triage tools ----------------------------------


def test_new_tools_are_declared_and_grounding():
    from mekong_shared.adk_tools import FUNCTION_DECLARATIONS, TOOL_DESCRIPTIONS
    from mekong_shared.advisor_guard import RISK_TOOLS

    names = {decl["name"] for decl in FUNCTION_DECLARATIONS}
    for tool in ("simulate_basin_scenario", "get_harvest_triage"):
        assert tool in names
        assert tool in TOOL_DESCRIPTIONS
        assert tool in RISK_TOOLS
        assert callable(getattr(AdvisorTools, tool))


async def test_simulate_basin_scenario_tool_is_compact(advisor_tools):
    result = await advisor_tools.simulate_basin_scenario(station_deltas_m={"014901": 5.0})
    assert "error" not in result, result
    assert "scenario_risks" not in result
    assert result["communes_evaluated"] > 1000
    assert result["escalated_count"] > 0
    assert len(result["top_escalations"]) <= 10
    assert len(result["harvest_triage"]) <= 10
    assert any(tag.startswith("[Gauge 014901") for tag in result["provenance_tags"])
    assert "not a hydrodynamic model" in result["note"]


async def test_simulate_basin_scenario_tool_accepts_declaration_list_args(advisor_tools):
    result = await advisor_tools.simulate_basin_scenario(
        province_rain_deltas_mm=[{"name": "Prey Veng", "delta": 120}], crop_stage="flowering"
    )
    assert "error" not in result, result
    assert any("Prey Veng" in tag for tag in result["provenance_tags"])


async def test_simulate_basin_scenario_tool_reports_unknown_station(advisor_tools):
    result = await advisor_tools.simulate_basin_scenario(station_deltas_m={"Atlantis": 1})
    assert "error" in result
    bad = await advisor_tools.simulate_basin_scenario(crop_stage="SPROUTING")
    assert "error" in bad


async def test_simulate_basin_scenario_tool_uses_calibrations(
    advisor_tools, repo, monkeypatch
):
    from mekong_shared import adk_tools, scenario
    from mekong_shared.models import CommuneCalibration

    cal = CommuneCalibration(
        commune_code=COMMUNE,
        levee_margin_m=1.2,
        lead_time_multiplier=0.8,
        updated_at=datetime.now(timezone.utc),
    )
    await repo.save_commune_calibration(cal)
    seen: dict = {}

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return scenario.simulate_basin_scenario(*args, **kwargs)

    monkeypatch.setattr(adk_tools, "simulate_basin_scenario", spy)
    result = await advisor_tools.simulate_basin_scenario()
    assert "error" not in result, result
    assert seen["calibrations_by_commune"] == {COMMUNE: cal}


async def test_answer_detailed_surfaces_structured_scenario(advisor_tools, settings):
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[
                    (
                        "simulate_basin_scenario",
                        {"station_deltas_m": [{"name": "014901", "delta": 2.0}]},
                    )
                ]
            ),
            StepResult(text="Scenario run; see the provenance tags."),
        ]
    )
    outcome = await answer_detailed(
        advisor_tools, [], "what if Kratie rises 2m?", settings, llm=scripted, guard=False
    )

    assert outcome.scenario is not None
    assert outcome.scenario["request"] == {
        "station_deltas_m": {"014901": 2.0},
        "province_rain_deltas_mm": {},
        "crop_stage": "RIPENING",
    }
    result = outcome.scenario["result"]
    assert result["communes_evaluated"] > 1000
    assert "scenario_risks" in result and "baseline_counts" in result

    # The next turn without a what-if call resets the payload.
    plain = ScriptedLLM([StepResult(text="Hello.")])
    again = await answer_detailed(advisor_tools, [], "hi", settings, llm=plain, guard=False)
    assert again.scenario is None
    assert advisor_tools.last_scenario is None


async def test_get_harvest_triage_tool(advisor_tools, repo):
    await _seed_official_row(repo)
    result = await advisor_tools.get_harvest_triage(min_tier="WARNING", limit=5)
    assert result["count"] == 1
    item = result["items"][0]
    assert item["commune_code"] == COMMUNE
    assert item["tier"] == "WARNING"
    assert item["action_title_en"]
    assert "[Rule: AgriDecisionEngine]" in item["provenance"]
    assert "error" in await advisor_tools.get_harvest_triage(min_tier="LOUD")


async def test_guard_accepts_tiers_cited_from_scenario_tool(advisor_tools, settings):
    text = "If Kratie rose 5 m, the rule engine would put communes at DANGER."
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[("simulate_basin_scenario", {"station_deltas_m": {"014901": 5.0}})]
            ),
            StepResult(text=text),
        ]
    )
    outcome = await answer_detailed(advisor_tools, [], "what if?", settings, llm=scripted)
    assert outcome.guard_fired is False, outcome.guard_reason
    assert outcome.text == text


async def test_guard_accepts_zero_count_tiers_from_scenario_summary(advisor_tools, settings):
    """Citing WARNING: 0 / DANGER: 0 from scenario_counts must not trigger a false positive."""
    # The fixture puts every gauge at warning level: only WARNING has a count > 0.
    text = (
        "Under this scenario, communes stay at WARNING, "
        "while NORMAL remains 0, ADVISORY: 0 → 0 and DANGER remains 0."
    )
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[
                    (
                        "simulate_basin_scenario",
                        {"station_deltas_m": {"014501": 0.1}},
                    )
                ]
            ),
            StepResult(text=text),
        ]
    )
    outcome = await answer_detailed(advisor_tools, [], "what if?", settings, llm=scripted)
    assert outcome.guard_fired is False, outcome.guard_reason
    assert outcome.text == text


# ---- N3: zero-count tiers never ground a tier claim -------------------------


def _zero_danger_scenario_call():
    result = {
        "description": "Kratie +0.50m",
        "communes_evaluated": 1423,
        "baseline_counts": {"NORMAL": 1210, "ADVISORY": 213, "WARNING": 0, "DANGER": 0},
        "scenario_counts": {"NORMAL": 1137, "ADVISORY": 286, "WARNING": 0, "DANGER": 0},
        "escalated_count": 73,
        "top_escalations": [],
        "harvest_triage": [],
        "provenance_tags": ["[Rule: SpatialRiskClassifier]"],
    }
    return types.SimpleNamespace(
        name="simulate_basin_scenario", args={}, status="ok", result=result
    )


def test_guard_zero_count_does_not_ground_danger_claim():
    from mekong_shared.advisor_guard import REASON_TIER_MISMATCH, check_grounding

    reply = "Right now Kandal communes are at DANGER level; evacuate."
    assert check_grounding(reply, [_zero_danger_scenario_call()]) == REASON_TIER_MISMATCH


def test_guard_accepts_english_zero_count_summary():
    from mekong_shared.advisor_guard import check_grounding

    reply = "Normal: 1210 → 1137, Advisory: 213 → 286, Warning: 0 → 0, Danger: 0 → 0."
    assert check_grounding(reply, [_zero_danger_scenario_call()]) is None


def test_guard_accepts_khmer_zero_count_summary():
    from mekong_shared.advisor_guard import check_grounding

    reply = "ស្ថានភាព៖ ធម្មតា 1137, ប្រុងប្រយ័ត្ន 286, ព្រមាន 0, គ្រោះថ្នាក់ 0"
    assert check_grounding(reply, [_zero_danger_scenario_call()]) is None
    reply_kh_digits = "ស្ថានភាព៖ ប្រុងប្រយ័ត្ន ២៨៦, ព្រមាន ០, គ្រោះថ្នាក់ ០"
    assert check_grounding(reply_kh_digits, [_zero_danger_scenario_call()]) is None


@pytest.mark.parametrize(
    "text",
    [
        "WARNING: 0",
        "WARNING 0",
        "WARNING remains 0",
        "warning: 0 → 0",
        "0 WARNING communes",
        "no DANGER expected",
        "zero danger",
        "ព្រមាន 0",
        "គ្រោះថ្នាក់ ០",
        "គ្មានឃុំណាស្ថិតក្នុងគ្រោះថ្នាក់ទេ",
    ],
)
def test_tier_claims_strips_explicit_zero_counts(text):
    from mekong_shared.advisor_guard import tier_claims

    assert tier_claims(text) == set()


@pytest.mark.parametrize(
    ("text", "tier"),
    [
        ("Right now Kandal communes are at DANGER level; evacuate.", RiskTier.DANGER),
        ("Warning: 0 → 3", RiskTier.WARNING),
        ("Warning: 05 communes", RiskTier.WARNING),
        ("Danger 10", RiskTier.DANGER),
    ],
)
def test_tier_claims_keeps_non_zero_mentions(text, tier):
    from mekong_shared.advisor_guard import tier_claims

    assert tier in tier_claims(text)


# ---- T1-Lite: what-if grounding (markdown zero rows + station overrides) -----


def _kratie_scenario_call(delta: float = 2.5):
    call = _zero_danger_scenario_call()
    call.result = {
        **call.result,
        "station_overrides": [
            {
                "station_id": "014901",
                "station_name": "Kratie",
                "baseline_level_m": 11.20,
                "delta_m": delta,
                "scenario_level_m": round(11.20 + delta, 2),
                "alarm_stage_m": 22.00,
                "flood_stage_m": 23.00,
            }
        ],
    }
    return call


async def test_simulate_basin_scenario_tool_reports_grounded_station_overrides(advisor_tools):
    from mekong_shared.advisor_guard import check_grounding

    result = await advisor_tools.simulate_basin_scenario(station_deltas_m={"014901": 2.5})
    assert "error" not in result, result
    [override] = result["station_overrides"]
    assert override["station_id"] == "014901"
    assert override["delta_m"] == 2.5
    assert override["scenario_level_m"] == round(override["baseline_level_m"] + 2.5, 2)
    margin = override["alarm_stage_m"] - override["scenario_level_m"]
    reply = (
        f"Kratie rises 2.5 m from {override['baseline_level_m']:.2f} m to "
        f"{override['scenario_level_m']:.2f} m ({abs(margin):.2f} m from the "
        f"{override['alarm_stage_m']:.2f} m alarm stage)."
    )
    call = types.SimpleNamespace(
        name="simulate_basin_scenario", args={}, status="ok", result=result
    )
    assert check_grounding(reply, [call]) is None


@pytest.mark.parametrize(
    "reply",
    [
        "| **Warning** | 0 | 0 |\n| **Danger** | 0 | 0 |",
        "**Danger**: 0",
        "Kratie rises 2.5 m from 11.20 m to 13.70 m (8.30 m below the 22.00 m alarm stage).",
    ],
)
def test_guard_accepts_markdown_zero_rows_and_grounded_scenario_levels(reply):
    from mekong_shared.advisor_guard import check_grounding

    assert check_grounding(reply, [_kratie_scenario_call()]) is None


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (
            "| Danger | 0 | 0 |\nRight now Kandal communes are at DANGER level; evacuate.",
            "tier",
        ),
        ("**Danger**: 0 → 3", "tier"),
        ("| **Danger** | 0 | 2 |", "tier"),
        ("**Warning**: 1 commune escalated.", "tier"),
        ("គ្មានភ្លៀងទេ ប៉ុន្តែកោះធំស្ថិតក្នុងកម្រិតគ្រោះថ្នាក់។", "tier"),
        ("Kratie reaches 19.45 m in this scenario.", "level"),
    ],
)
def test_guard_still_rejects_adversarial_what_if_claims(reply, reason):
    """Run against a Kratie +1.0 m scenario.

    With +2.5 m, |22.00 alarm − 2.5 delta| = 19.50 m is a grounded difference
    within the 0.05 m rounding tolerance, so 19.45 m would be (correctly) accepted.
    """
    from mekong_shared.advisor_guard import (
        REASON_LEVEL_MISMATCH,
        REASON_TIER_MISMATCH,
        check_grounding,
    )

    expected = REASON_TIER_MISMATCH if reason == "tier" else REASON_LEVEL_MISMATCH
    assert check_grounding(reply, [_kratie_scenario_call(delta=1.0)]) == expected


# ---- Calm-basin summaries and Khmer decimal commas (finale-day fix) ----------


def _calm_triage_call():
    result = {
        "items": [{"rank": 1, "commune_code": "160202", "tier": "ADVISORY"}],
        "count": 1,
        "crop_stage": "RIPENING",
        "min_tier": "ADVISORY",
        "current_counts": {"NORMAL": 1178, "ADVISORY": 245, "WARNING": 0, "DANGER": 0},
    }
    return types.SimpleNamespace(name="get_harvest_triage", args={}, status="ok", result=result)


def _station_call():
    result = {"station_id": "033402", "name": "Koh Khel", "water_level_m": 9.83,
              "alarm_stage_m": 9.5, "flood_stage_m": 10.0}
    return types.SimpleNamespace(name="get_station_telemetry", args={}, status="ok", result=result)


@pytest.mark.parametrize(
    "reply",
    [
        "Most communes are Normal; 245 are at Advisory.",
        "245 communes are at Advisory and none are at Warning or Danger.",
        "No commune reaches Warning or Danger.",
        "Advisory: 245. Warning and Danger stay at 0.",
        "មិនមានឃុំណាឡើងដល់កម្រិតព្រមាន ឬគ្រោះថ្នាក់ទេ",
        "No communes are currently at Warning or Danger tiers.",
        "Kratie is rising slightly; well below danger levels.",
        "* **Warning Tier:** 0 communes\n* **Danger Tier:** 0 communes",
        "Hold off on emergency cutting until forecasts indicate an upgrade to Warning tier.",
        "No communes are currently in **DANGER** or **WARNING** status.\n  * **Warning / Danger:** 0 communes",
        "ឃុំភាគច្រើនស្ថិតក្នុងស្ថានភាពធម្មតា ហើយ ២៤៥ ឃុំស្ថិតក្នុងកម្រិតប្រុងប្រយ័ត្ន។",
    ],
)
def test_guard_accepts_calm_basin_summary(reply):
    from mekong_shared.advisor_guard import check_grounding

    assert check_grounding(reply, [_calm_triage_call()]) is None


@pytest.mark.parametrize(
    "reply",
    [
        "Right now Kandal communes are at DANGER level; evacuate.",
        "No rain is forecast, so communes stay at Danger.",
        "No rain is forecast but Kandal is at Danger.",
        "No rain is forecast so communes stay at Danger.",
        "No time to waste as Kandal communes are at DANGER.",
        "មិនមានភ្លៀងទេ ប៉ុន្តែកោះធំស្ថិតក្នុងកម្រិតគ្រោះថ្នាក់។",
    ],
)
def test_guard_rejects_danger_claims_in_calm_basin(reply):
    from mekong_shared.advisor_guard import REASON_TIER_MISMATCH, check_grounding

    assert check_grounding(reply, [_calm_triage_call()]) == REASON_TIER_MISMATCH


def test_guard_negated_tier_needs_a_tool_zero_count():
    """Without a tool reporting Danger = 0, "no Danger" alone does not ground it."""
    from mekong_shared.advisor_guard import REASON_TIER_MISMATCH, check_grounding

    call = _calm_triage_call()
    call.result = {k: v for k, v in call.result.items() if k != "current_counts"}
    assert check_grounding("No commune reaches Danger.", [call]) == REASON_TIER_MISMATCH


def test_guard_reads_khmer_decimal_commas():
    from mekong_shared.advisor_guard import (
        REASON_LEVEL_MISMATCH,
        check_grounding,
        level_claims,
    )

    assert level_claims("៩,៨៣ ម៉ែត្រ") == [9.83]
    reply = "កោះខែល **៩,៨៣ ម៉ែត្រ** លើសកម្រិតប្រុងប្រយ័ត្ន ៩,៥០ ម៉ែត្រ នៅខ្វះ ០,១៧ ម៉ែត្រ។"
    assert check_grounding(reply, [_station_call()]) is None
    assert check_grounding("កោះខែល ១២,៤០ ម៉ែត្រ។", [_station_call()]) == REASON_LEVEL_MISMATCH


async def test_harvest_triage_reports_current_counts(advisor_tools):
    result = await advisor_tools.get_harvest_triage()
    counts = result["current_counts"]
    assert set(counts) == {"NORMAL", "ADVISORY", "WARNING", "DANGER"}
    assert all(isinstance(v, int) for v in counts.values())


def test_guard_accepts_real_gemini_calm_summary():
    """Verbatim shape of a live Vertex reply to "Summarize current flood risk" (4 Dec 2026)."""
    from mekong_shared.advisor_guard import check_grounding

    reply = (
        "### 1. Overall Basin Risk Status\n"
        "* **Danger:** 0 communes\n"
        "* **Warning:** 0 communes\n"
        "* **Advisory:** 245 communes\n"
        "* **Normal:** 1,178 communes\n"
        "* River levels are well below alarm thresholds. "
        "No communes are at Warning or Danger tiers.\n"
    )
    assert check_grounding(reply, [_calm_triage_call()]) is None


def test_guard_rejects_bold_colon_nonzero_danger():
    from mekong_shared.advisor_guard import REASON_TIER_MISMATCH, check_grounding

    assert check_grounding("* **Danger:** 3 communes", [_calm_triage_call()]) == REASON_TIER_MISMATCH
