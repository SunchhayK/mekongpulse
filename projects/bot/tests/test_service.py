"""BotService flows: subscribe, risk, location, advisor, callbacks."""

from __future__ import annotations

import sys
import types
from datetime import datetime, timezone

import pytest

from mekong_shared.adk_agent import ScriptedLLM, StepResult
from mekong_shared.models import AudioRef, CommuneRisk, CropStage, FloodReason, RiskTier

from mekong_bot.service import FIELD_REPORT_CHOICES, BotService

from support import (
    FieldReportingRepository,
    seed_warning_observations,
    warning_snapshot,
)

COMMUNE = "030502"  # Kampong Cham town, served by 019802


async def test_start_returns_bilingual_welcome(service):
    reply = await service.start("1")
    assert "Mekong Pulse (មេគង្គភលស៍)" in reply.text
    assert "/help" in reply.text
    assert "ជំនន់" in reply.text
    assert reply.buttons is None


async def test_subscribe_by_code_offers_stage_buttons(service):
    reply = await service.subscribe("1", COMMUNE)
    assert "កំពង់ចាម" in reply.text
    assert reply.buttons is not None
    data = {row[0][1] for row in reply.buttons}
    assert data == {f"crop:{COMMUNE}:{stage.value}" for stage in CropStage}


async def test_subscribe_multi_match_returns_pick_list(service):
    reply = await service.subscribe("1", "Koh Thom")
    assert reply.buttons is not None
    data = {row[0][1] for row in reply.buttons}
    assert {"sub:080404", "sub:080405"} <= data
    assert any("Kaoh Thum" in row[0][0] for row in reply.buttons)


async def test_subscribe_unknown_query(service):
    reply = await service.subscribe("1", "zzzz")
    assert "Could not find" in reply.text
    assert reply.buttons is None


async def test_subscribe_stage_persists(service, repo):
    reply = await service.subscribe_stage("1", COMMUNE, "RIPENING")
    assert "✅" in reply.text
    assert "/risk" in reply.text
    sub = repo.subscriptions[("1", COMMUNE)]
    assert sub.crop_stage is CropStage.RIPENING


async def test_subscribe_stage_unknown_code_and_stage(service):
    missing = await service.subscribe_stage("1", "999999", "RIPENING")
    assert "Could not find" in missing.text
    bad_stage = await service.subscribe_stage("1", COMMUNE, "HARVEST")
    assert "Unknown crop stage" in bad_stage.text


async def test_my_subscriptions_empty_then_listed(service):
    empty = await service.my_subscriptions("1")
    assert "No subscriptions yet" in empty.text
    await service.subscribe_stage("1", COMMUNE, "TILLERING")
    listed = await service.my_subscriptions("1")
    assert "កំពង់ចាម" in listed.text
    assert "TILLERING" in listed.text
    assert f"/risk {COMMUNE}" in listed.text


async def test_unsubscribe_flow(service):
    await service.subscribe_stage("1", COMMUNE, "RIPENING")
    removed = await service.unsubscribe("1", COMMUNE)
    assert "🔕" in removed.text
    again = await service.unsubscribe("1", COMMUNE)
    assert "Not subscribed" in again.text


async def test_risk_card_uses_subscription_stage_and_warning_telemetry(service, repo):
    await seed_warning_observations(repo)
    await service.subscribe_stage("1", COMMUNE, "RIPENING")
    reply = await service.risk("1")
    assert "កំពង់ចាម" in reply.text
    assert "ព្រមាន" in reply.text  # WARNING label
    assert "ប្រមូលផល" in reply.text  # harvest instruction
    assert "harvest" in reply.text.lower()
    assert reply.buttons is None  # already subscribed


async def test_risk_for_unsubscribed_offers_subscribe_button(service, repo):
    await seed_warning_observations(repo)
    reply = await service.risk("9", COMMUNE)
    assert reply.buttons == [[("🔔 ចុះឈ្មោះតាមដាន / Subscribe to alerts", f"sub:{COMMUNE}")]]


async def test_risk_for_unsubscribed_never_defaults_to_harvest(service, repo):
    """Non-subscriber at WARNING: stage unknown => no emergency harvest, prompt to set stage."""
    await seed_warning_observations(repo)
    reply = await service.risk("9", COMMUNE)
    assert "Emergency harvest" not in reply.text
    assert "ប្រមូលផលបន្ទាន់" not in reply.text
    assert "crop stage" in reply.text.lower()


async def test_risk_for_rice_subscriber_without_stage_offers_stage_buttons(service, repo):
    await seed_warning_observations(repo)
    await repo.upsert_subscription("9", COMMUNE, None, crop_type="RICE")
    reply = await service.risk("9", COMMUNE)
    assert "Emergency harvest" not in reply.text
    assert reply.buttons is not None
    data = {row[0][1] for row in reply.buttons}
    assert data == {f"crop:{COMMUNE}:{stage.value}" for stage in CropStage}


async def test_risk_without_subscription_hint(service):
    reply = await service.risk("1")
    assert "/subscribe" in reply.text


async def test_location_resolves_and_reports(service, repo, pipeline):
    await seed_warning_observations(repo)
    reply = await service.location("1", 11.266, 105.033)
    assert "ខ្ពប" in reply.text  # Khpob, the commune the demo pin lands in
    assert reply.buttons is not None  # offering subscribe


async def test_location_outside_basin_is_polite(service):
    reply = await service.location("1", 14.058, 108.277)
    assert "outside" in reply.text.lower()
    assert reply.buttons is None


async def test_location_already_subscribed_has_no_button(service, repo):
    await seed_warning_observations(repo)
    await service.subscribe_stage("1", "081001", "RIPENING")
    reply = await service.location("1", 11.266, 105.033)
    assert reply.buttons is None


async def test_advisor_without_gemini_key_friendly_fallback(service):
    reply = await service.advisor("1", "Should I harvest tonight?")
    assert "/risk" in reply.text
    assert "GEMINI_API_KEY" in reply.text


async def test_advisor_scripted_llm_grounds_answer_and_persists_turns(
    settings, pipeline, repo
):
    await seed_warning_observations(repo)
    scripted = ScriptedLLM(
        [
            StepResult(
                calls=[
                    ("get_station_telemetry", {"station_id": "019802"}),
                    (
                        "evaluate_crop_directive",
                        {"commune_id": COMMUNE, "crop_stage": "RIPENING"},
                    ),
                ]
            ),
            StepResult(text="Water at Kompong Cham is 15.5m; harvest now."),
        ]
    )
    service = BotService(settings, pipeline, repo, llm=scripted)

    reply = await service.advisor("1", "Rising water tonight at Kampong Cham?")
    assert reply.text == "Water at Kompong Cham is 15.5m; harvest now."

    # grounded tool responses were handed back to the model
    responses = {
        part["function_response"]["name"]: part["function_response"]["response"]
        for content in scripted.contents_seen[1]
        if content.get("role") == "user"
        for part in content["parts"]
        if "function_response" in part
    }
    assert responses["get_station_telemetry"]["water_level_m"] == 15.5
    assert responses["evaluate_crop_directive"]["primary_directive"] == (
        "EMERGENCY_HARVEST_ACCELERATION"
    )

    # conversation persisted for future context
    turns = await repo.recent_turns("1")
    assert [t.role for t in turns] == ["user", "assistant"]
    assert turns[-1].content == reply.text


async def test_advisor_guard_replaces_ungrounded_claim_with_official_status(
    settings, pipeline, repo
):
    """A risk claim with no risk tool call never reaches the farmer verbatim."""
    await repo.save_commune_risks(
        [
            CommuneRisk(
                commune_code=COMMUNE,
                commune_name_kh="កំពង់ចាម",
                commune_name_en="Kampong Cham",
                province="Kampong Cham",
                tier=RiskTier.WARNING,
                score=72,
                reason=FloodReason.RIVER_OVERFLOW,
                updated_at=datetime.now(timezone.utc),
            )
        ]
    )
    await repo.upsert_subscription("1", COMMUNE, "TILLERING")
    scripted = ScriptedLLM([StepResult(text="Your commune is NORMAL and safe, river 3.0 m.")])
    service = BotService(settings, pipeline, repo, llm=scripted)

    reply = await service.advisor("1", "Is my commune safe?")

    assert "NORMAL" not in reply.text and "3.0 m" not in reply.text
    assert "could not be verified" in reply.text
    assert f"commune?code={COMMUNE}" in reply.text  # official line for the subscribed commune
    assert "**Warning**" in reply.text
    turns = await repo.recent_turns("1")
    assert turns[-1].content == reply.text  # the unverified claim is not persisted either


async def test_callback_routing(service, repo):
    stage_prompt = await service.callback("1", f"sub:{COMMUNE}")
    assert stage_prompt.buttons is not None

    subscribed = await service.callback("1", f"crop:{COMMUNE}:TILLERING")
    assert "✅" in subscribed.text
    assert repo.subscriptions[("1", COMMUNE)].crop_stage is CropStage.TILLERING

    await seed_warning_observations(repo)
    card = await service.callback("1", f"risk:{COMMUNE}")
    assert "កំពង់ចាម" in card.text

    unknown = await service.callback("1", "bogus")
    assert "Unknown action" in unknown.text


async def test_risk_stationless_commune_is_graceful(service):
    from mekong_shared.models import Commune

    orphan = Commune(
        code="999001",
        name_kh="ឃុំសាកល្បង",
        name_en="Orphan Test",
        nearest_station_id=None,
        distance_to_station_km=None,
    )
    await service.repo.seed_communes([orphan])
    reply = await service.risk("1", orphan.code)
    assert "No station telemetry" in reply.text


async def test_estimated_telemetry_noted_in_card(settings, pipeline, repo):
    """INV-03: fallback readings are labelled in the farmer-facing card."""
    snapshot = warning_snapshot("019802").model_copy(
        update={"is_stale_fallback": True, "source": "fallback", "fallback_offset_m": -0.25}
    )
    await repo.save_observation(snapshot)
    service = BotService(settings, pipeline, repo)
    reply = await service.risk("1", COMMUNE)
    assert "estimated" in reply.text.lower()
    assert "Flood Danger" in reply.text or "Danger" in reply.text  # escalated conservatively


async def test_risk_reply_attaches_voice_bytes(service, settings, pipeline, repo):
    """Risk lookups ask for audio and ship clip bytes — Telegram can't fetch localhost URLs."""
    await seed_warning_observations(repo)
    key = "030502/warning_test.mp3"
    (settings.audio_dir / "030502").mkdir(parents=True, exist_ok=True)
    (settings.audio_dir / key).write_bytes(b"MP3DATA")

    real_assess = pipeline.assess_commune

    async def fake_assess(commune_code, crop_stage, *, with_audio=False, **kwargs):
        assert with_audio is True
        result = await real_assess(commune_code, crop_stage, **kwargs)
        return result.model_copy(
            update={
                "audio": AudioRef(
                    uri=f"local:{key}", url=f"http://localhost:8080/audio/{key}"
                )
            }
        )

    pipeline.assess_commune = fake_assess
    reply = await service.risk("1", COMMUNE)
    assert reply.audio_bytes == b"MP3DATA"


async def test_location_reply_preserves_voice_bytes(service, settings, pipeline, repo):
    """GPS pin location replies must forward the Khmer voice note bytes from _risk_for."""
    await seed_warning_observations(repo)
    key = "081001/location_test.mp3"
    (settings.audio_dir / "081001").mkdir(parents=True, exist_ok=True)
    (settings.audio_dir / key).write_bytes(b"MP3LOC")

    real_assess = pipeline.assess_commune

    async def fake_assess(commune_code, crop_stage, *, with_audio=False, **kwargs):
        assert with_audio is True
        result = await real_assess(commune_code, crop_stage, **kwargs)
        return result.model_copy(
            update={
                "audio": AudioRef(
                    uri=f"local:{key}", url=f"http://localhost:8080/audio/{key}"
                )
            }
        )

    pipeline.assess_commune = fake_assess
    reply = await service.location("1", 11.266, 105.033)
    assert "ខ្ពប" in reply.text
    assert reply.buttons is not None
    assert reply.audio_bytes == b"MP3LOC"


async def test_risk_reply_without_tts_is_text_only(service, repo):
    await seed_warning_observations(repo)
    reply = await service.risk("1", COMMUNE)
    assert reply.audio_bytes is None


async def test_report_without_subscriptions_suggests_subscribe(service):
    reply = await service.report("1")
    assert "/subscribe" in reply.text
    assert reply.buttons is None


async def test_report_lists_subscribed_communes_capped_at_eight(pipeline, settings):
    repo = FieldReportingRepository()
    await repo.init()
    service = BotService(settings, pipeline, repo)
    codes = [c.code for c in pipeline.gazetteer.all_communes()][:10]
    for code in codes:
        await repo.upsert_subscription("1", code, "RIPENING")

    reply = await service.report("1")

    assert reply.buttons is not None
    assert [row[0][1] for row in reply.buttons] == [f"fr:{code}" for code in codes[:8]]


async def test_report_flow_end_to_end_writes_field_report(pipeline, settings):
    repo = FieldReportingRepository()
    await repo.init()
    service = BotService(settings, pipeline, repo)
    await service.subscribe_stage("1", COMMUNE, "RIPENING")

    prompt = await service.report("1")
    # a single subscription still gets a button (one tap of friction, not zero)
    assert prompt.buttons is not None
    assert [row[0][1] for row in prompt.buttons] == [f"fr:{COMMUNE}"]
    assert prompt.edit is False

    picker = await service.callback("1", f"fr:{COMMUNE}")
    assert "កំពង់ចាម" in picker.text
    assert [row[0][1] for row in picker.buttons] == [
        f"frr:{COMMUNE}:{value}" for value, _ in FIELD_REPORT_CHOICES
    ]
    assert picker.edit is True  # replaces the picker message

    thanks = await service.callback("1", f"frr:{COMMUNE}:no_water", reporter="Sok")
    assert "កំពង់ចាម" in thanks.text
    assert "officials" in thanks.text
    assert thanks.edit is True  # collapses the stale picker into the confirmation

    (saved,) = repo.field_reports
    assert saved.commune_code == COMMUNE
    assert saved.status.value == "no_water"
    assert saved.reporter_label == "Sok"
    assert saved.source == "telegram"
    assert saved.note is None
    assert saved.id
    assert isinstance(saved.reported_at, datetime) and saved.reported_at.tzinfo is not None


async def test_report_callbacks_unknown_commune_and_status(service):
    missing = await service.callback("1", "fr:999999")
    assert "Could not find" in missing.text
    missing_save = await service.callback("1", "frr:999999:water_reached", reporter="x")
    assert "Could not find" in missing_save.text
    bad_status = await service.callback("1", f"frr:{COMMUNE}:monsoon")
    assert "Unknown water status" in bad_status.text


async def test_digest_replies_with_khmer_text_from_builder(service, monkeypatch):
    seen = {}

    async def fake_build(repo, settings):
        seen["repo"] = repo
        seen["settings"] = settings
        return ("📰 របាយការណ៍ប្រចាំថ្ងៃ", "Today's digest")

    module = types.ModuleType("mekong_shared.digest")
    module.build_digest = fake_build
    monkeypatch.setitem(sys.modules, "mekong_shared.digest", module)

    reply = await service.digest("1")

    assert reply.text == "📰 របាយការណ៍ប្រចាំថ្ងៃ"
    assert seen["repo"] is service.repo
    assert seen["settings"] is service.settings


async def test_digest_unavailable_on_import_or_build_failure(service, monkeypatch):
    monkeypatch.setitem(sys.modules, "mekong_shared.digest", None)  # import fails
    missing = await service.digest("1")
    assert "unavailable" in missing.text

    module = types.ModuleType("mekong_shared.digest")

    async def broken(repo, settings):
        raise RuntimeError("boom")

    module.build_digest = broken
    monkeypatch.setitem(sys.modules, "mekong_shared.digest", module)
    failed = await service.digest("1")
    assert "unavailable" in failed.text


async def test_digest_with_real_shared_builder_when_available(service):
    pytest.importorskip("mekong_shared.digest")

    reply = await service.digest("1")

    assert "Mekong Pulse (មេគង្គភលស៍)" in reply.text
    assert "unavailable" not in reply.text


async def test_subscribe_crop_type_planting_date_and_stage_confirm(service, repo):
    from datetime import date
    from mekong_shared.models import CropType

    # Subscribe with VEGETABLES crop type
    veg = await service.subscribe("1", f"{COMMUNE} VEGETABLES")
    assert "✅" in veg.text
    assert repo.subscriptions[("1", COMMUNE)].crop_type is CropType.VEGETABLES

    # Switch to LIVESTOCK via callback
    live = await service.callback("1", f"croptype:{COMMUNE}:LIVESTOCK")
    assert "✅" in live.text
    assert repo.subscriptions[("1", COMMUNE)].crop_type is CropType.LIVESTOCK

    # Subscribe with RICE + planting_date
    planted = date(2026, 7, 1)
    rice = await service.subscribe("2", f"{COMMUNE} RICE {planted.isoformat()}")
    assert "✅" in rice.text
    assert planted.isoformat() in rice.text
    sub = repo.subscriptions[("2", COMMUNE)]
    assert sub.crop_type is CropType.RICE
    assert sub.planting_date == planted

    # One-tap stage advancement confirmation callback preserves planting_date
    confirmed = await service.callback("2", f"stage_confirm:{COMMUNE}:FLOWERING")
    assert confirmed.edit is True
    assert "FLOWERING" in confirmed.text or "Flowering" in confirmed.text
    updated = repo.subscriptions[("2", COMMUNE)]
    assert updated.crop_stage == CropStage.FLOWERING
    assert updated.planting_date == planted


async def test_risk_card_surfaces_forecast_and_confidence():
    from datetime import timezone
    from mekong_shared.models import AssessmentResult, Directive, Urgency

    now = datetime.now(timezone.utc)
    result = AssessmentResult(
        commune_code=COMMUNE,
        commune_name_kh="កំពង់ចាម",
        commune_name_en="Kampong Cham",
        risk_tier=RiskTier.WARNING,
        score=74,
        lead_time_hours=36,
        directive="EMERGENCY_HARVEST_ACCELERATION",
        directives=[
            Directive(
                action_code="EMERGENCY_HARVEST_ACCELERATION",
                family="HARVEST",
                title_en="Harvest early",
                title_kh="ប្រមូលផលមុនកាលកំណត់",
                instruction_en="Harvest mature rice now.",
                instruction_kh="ប្រមូលផលស្រូវទុំឥឡូវនេះ។",
                urgency=Urgency.HIGH,
            )
        ],
        khmer_bulletin="សេចក្តីប្រកាស",
        english_bulletin="Bulletin",
        generated_at=now,
        forecast_tier=RiskTier.DANGER,
        forecast_lead_days=5,
        forecast_horizon_days=7,
        confidence_score=84,
        confidence_level="high",
    )
    card = BotService._risk_card(result)
    assert "7-day outlook: May reach Danger in about 5 days" in card
    assert "ក្នុងប្រហែល 5 ថ្ងៃទៀត" in card
    assert "Forecast reliability: High (84%)" in card
    assert "━━━━━━━━━━━━━━━" in card

    plain = result.model_copy(
        update={"forecast_tier": None, "forecast_lead_days": None, "confidence_score": None}
    )
    plain_card = BotService._risk_card(plain)
    assert "outlook" not in plain_card.lower()
    assert "reliability" not in plain_card.lower()


async def test_digest_and_adk_tools_surface_forecast_and_confidence(service, repo):
    from datetime import timezone
    from mekong_shared.digest import build_digest
    from mekong_shared.models import CommuneRisk, FloodReason

    await seed_warning_observations(repo)
    now = datetime.now(timezone.utc)
    await repo.save_commune_risks(
        [
            CommuneRisk(
                commune_code=COMMUNE,
                commune_name_kh="កំពង់ចាម",
                commune_name_en="Kampong Cham",
                province="Kampong Cham",
                tier=RiskTier.WARNING,
                score=72,
                reason=FloodReason.RIVER_PULSE,
                lead_time_hours=24,
                station_id="019802",
                station_level_m=15.5,
                forecast_tier=RiskTier.DANGER,
                forecast_lead_days=4,
                forecast_horizon_days=7,
                confidence_score=82,
                confidence_level="high",
                forecast_sources=["glofas_v4", "weathernext_3"],
                updated_at=now,
            )
        ]
    )

    kh, en = await build_digest(repo, service.settings)
    assert "ភាពជឿជាក់ 82%" in kh
    assert "ទំនោរ 7 ថ្ងៃ" in kh
    assert "reliability 82%" in en
    assert "7-day outlook:" in en and "in ~4d" in en

    risk_out = await service.tools.get_commune_risk(COMMUNE)
    assert risk_out["confidence_score"] == 82
    assert risk_out["confidence_level"] == "high"
    assert risk_out["forecast_tier"] == "DANGER"
    assert risk_out["forecast_lead_days"] == 4
    assert risk_out["forecast_horizon_days"] == 7

    ev_out = await service.tools.get_commune_evidence(COMMUNE)
    assert "confidence_score" in ev_out
    assert "confidence_level" in ev_out
    assert "forecast_tier" in ev_out
    assert "forecast_lead_days" in ev_out
    assert "forecast_horizon_days" in ev_out


async def test_risk_propagates_subscriber_crop_type_vegetables_and_livestock(service, repo):
    """FR-02: /risk forwards subscriber crop_type (VEGETABLES, LIVESTOCK) into assess_commune."""
    await seed_warning_observations(repo)

    # Start as RICE RIPENING, switch to VEGETABLES -> crop_stage cleared and vegetable advice shown
    await service.subscribe_stage("10", COMMUNE, "RIPENING")
    await service.callback("10", f"croptype:{COMMUNE}:VEGETABLES")
    assert repo.subscriptions[("10", COMMUNE)].crop_stage is None
    veg_reply = await service.risk("10")
    assert "vegetable" in veg_reply.text.lower()
    assert "បន្លែ" in veg_reply.text
    assert "harvest ripened rice" not in veg_reply.text.lower()

    # LIVESTOCK subscriber gets livestock relocation guidance on /risk
    await service.subscribe("11", f"{COMMUNE} LIVESTOCK")
    live_reply = await service.risk("11")
    assert "livestock" in live_reply.text.lower()
    assert "សត្វពាហនៈ" in live_reply.text
    assert "harvest ripened rice" not in live_reply.text.lower()
