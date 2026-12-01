"""TEST-AGR-01, TEST-AGR-02, AC-05: agronomic directive engine."""

from __future__ import annotations

from mekong_shared.agronomy import AgriDecisionEngine, primary_directive
from mekong_shared.models import CropStage, RiskTier, Urgency

engine = AgriDecisionEngine()


def test_test_agr_01_warning_ripening_harvest_directive():
    """TEST-AGR-01: WARNING + RIPENING => emergency harvest with Khmer text."""
    directives = engine.evaluate(RiskTier.WARNING, CropStage.RIPENING, lead_time_hours=48)
    primary = primary_directive(directives)
    assert primary.action_code == "EMERGENCY_HARVEST_ACCELERATION"
    assert primary.urgency is Urgency.HIGH
    assert "ប្រមូលផល" in primary.instruction_kh
    assert "48" in primary.instruction_en


def test_test_agr_02_advisory_vegetative_heavy_rain_hold_fertilizer():
    """TEST-AGR-02: ADVISORY + VEGETATIVE + 65mm rain => fertilizer hold."""
    directives = engine.evaluate(
        RiskTier.ADVISORY, CropStage.VEGETATIVE, rain_48h_mm=65.0, soil_moisture_pct=88.0
    )
    hold = next(d for d in directives if d.action_code == "HOLD_CHEMICAL_FERTILIZER")
    assert "ផ្អាកការបាចជី" in hold.instruction_kh
    assert hold.family == "FERTILIZER_HOLD"
    assert hold.urgency is Urgency.MEDIUM  # ADVISORY tier


def test_ac05_heavy_rain_tillering_triggers_hold():
    """AC-05: >60mm rain + saturated soil at tillering => must trigger hold."""
    directives = engine.evaluate(
        RiskTier.ADVISORY, CropStage.TILLERING, rain_48h_mm=65.0, soil_moisture_pct=90.0
    )
    assert any(d.action_code == "HOLD_CHEMICAL_FERTILIZER" for d in directives)


def test_light_rain_does_not_trigger_hold():
    directives = engine.evaluate(RiskTier.ADVISORY, CropStage.VEGETATIVE, rain_48h_mm=45.0)
    assert all(d.action_code != "HOLD_CHEMICAL_FERTILIZER" for d in directives)


def test_ripening_heavy_rain_does_not_hold_fertilizer():
    """Fertilizer advice targets young rice; ripening rice gets harvest readiness guidance."""
    directives = engine.evaluate(RiskTier.ADVISORY, CropStage.RIPENING, rain_48h_mm=65.0)
    codes = [d.action_code for d in directives]
    assert "HOLD_CHEMICAL_FERTILIZER" not in codes
    assert "MONITOR_NORMAL_OPERATIONS" not in codes
    assert codes == ["ADVISORY_PREPARE_HARVEST"]


def test_normal_operations_monitor_only():
    directives = engine.evaluate(RiskTier.NORMAL, CropStage.TILLERING)
    assert [d.action_code for d in directives] == ["MONITOR_NORMAL_OPERATIONS"]
    assert directives[0].urgency is Urgency.INFO


def test_danger_ripening_ordered_directives():
    directives = engine.evaluate(
        RiskTier.DANGER, CropStage.RIPENING, rain_48h_mm=70.0, lead_time_hours=12
    )
    codes = [d.action_code for d in directives]
    assert codes == [
        "EMERGENCY_HARVEST_ACCELERATION",
        "SLUICE_OPEN",
        "PROTECT_ASSETS_HIGH_GROUND",
    ]
    assert directives[0].urgency is Urgency.HIGH


def test_danger_tillering_includes_sluice_but_no_harvest():
    directives = engine.evaluate(
        RiskTier.DANGER, CropStage.TILLERING, rain_48h_mm=65.0, lead_time_hours=6
    )
    codes = [d.action_code for d in directives]
    assert "HOLD_CHEMICAL_FERTILIZER" in codes
    assert "SLUICE_OPEN" in codes
    assert "EMERGENCY_HARVEST_ACCELERATION" not in codes


def test_warning_non_ripening_still_sluice():
    directives = engine.evaluate(RiskTier.WARNING, CropStage.FLOWERING)
    codes = [d.action_code for d in directives]
    assert codes == ["FLOWERING_SUBMERGENCE_PROTECTION", "SLUICE_OPEN"]


def test_all_khmer_strings_present():
    for tier, stage in [
        (RiskTier.NORMAL, CropStage.TILLERING),
        (RiskTier.WARNING, CropStage.RIPENING),
        (RiskTier.DANGER, CropStage.VEGETATIVE),
    ]:
        for d in engine.evaluate(tier, stage, rain_48h_mm=70.0):
            assert d.title_kh and d.instruction_kh
            assert d.title_en and d.instruction_en


def test_stage_for_planting_date_boundaries():
    """IMP-10: 90-120 day rice cycle stage boundaries."""
    from datetime import date
    from mekong_shared.agronomy import stage_for_planting_date

    today = date(2026, 10, 16)
    assert stage_for_planting_date(date(2026, 10, 1), today) is CropStage.TILLERING  # 15d
    assert stage_for_planting_date(date(2026, 9, 16), today) is CropStage.TILLERING  # 30d
    assert stage_for_planting_date(date(2026, 9, 15), today) is CropStage.VEGETATIVE  # 31d
    assert stage_for_planting_date(date(2026, 8, 17), today) is CropStage.VEGETATIVE  # 60d
    assert stage_for_planting_date(date(2026, 8, 16), today) is CropStage.FLOWERING  # 61d
    assert stage_for_planting_date(date(2026, 7, 18), today) is CropStage.FLOWERING  # 90d
    assert stage_for_planting_date(date(2026, 7, 17), today) is CropStage.RIPENING  # 91d


def test_vegetables_and_livestock_directives_bilingual():
    """IMP-10: VEGETABLES and LIVESTOCK profiles emit bilingual Khmer + English directives."""
    from mekong_shared.models import CropType

    veg_warn = engine.evaluate(
        RiskTier.WARNING,
        CropStage.VEGETATIVE,
        rain_48h_mm=60.0,
        lead_time_hours=24,
        crop_type=CropType.VEGETABLES,
    )
    veg_codes = [d.action_code for d in veg_warn]
    assert "VEGETABLE_EARLY_HARVEST" in veg_codes
    assert "VEGETABLE_RAISED_BED_DRAINAGE" in veg_codes
    assert "VEGETABLE_HOLD_SPRAY_AND_MULCH" in veg_codes
    assert all(d.title_kh and d.instruction_kh and d.title_en and d.instruction_en for d in veg_warn)

    live_danger = engine.evaluate(
        RiskTier.DANGER,
        CropStage.RIPENING,
        lead_time_hours=12,
        crop_type=CropType.LIVESTOCK,
    )
    live_codes = [d.action_code for d in live_danger]
    assert "LIVESTOCK_EVACUATE_HIGH_GROUND" in live_codes
    assert "LIVESTOCK_SECURE_SHELTER_AND_WATER" in live_codes
    assert all(d.title_kh and d.instruction_kh and d.title_en and d.instruction_en for d in live_danger)


def test_find_stage_advances_identifies_advanced_rice_subscriptions():
    """IMP-10: digest.find_stage_advances detects rice subscriptions due for stage confirmation."""
    from datetime import date
    from mekong_shared.digest import find_stage_advances
    from mekong_shared.models import CropType, Subscription

    today = date(2026, 10, 16)
    subs = [
        Subscription(
            telegram_chat_id="1",
            commune_id="080404",
            crop_stage=CropStage.TILLERING,
            crop_type=CropType.RICE,
            planting_date=date(2026, 9, 1),  # 45d -> VEGETATIVE
        ),
        Subscription(
            telegram_chat_id="2",
            commune_id="080404",
            crop_stage=CropStage.VEGETATIVE,
            crop_type=CropType.RICE,
            planting_date=date(2026, 9, 1),  # already VEGETATIVE -> skip
        ),
        Subscription(
            telegram_chat_id="3",
            commune_id="080404",
            crop_stage=CropStage.TILLERING,
            crop_type=CropType.VEGETABLES,
            planting_date=date(2026, 9, 1),  # non-rice -> skip
        ),
    ]
    advances = find_stage_advances(subs, today)
    assert len(advances) == 1
    assert advances[0].subscription.telegram_chat_id == "1"
    assert advances[0].previous_stage is CropStage.TILLERING
    assert advances[0].suggested_stage is CropStage.VEGETATIVE
    assert advances[0].days_since_planting == 45


def test_multiday_forecast_adds_early_preparation_directive():
    directives = engine.evaluate(
        RiskTier.ADVISORY,
        CropStage.RIPENING,
        rain_7d_mm=150.0,
        forecast_tier=RiskTier.WARNING,
        forecast_lead_days=5,
    )
    prep = next(d for d in directives if d.action_code == "MULTIDAY_FLOOD_PREPARATION")
    assert prep.urgency is Urgency.MEDIUM
    assert "5 days" in prep.instruction_en
    assert "5 ថ្ងៃ" in prep.instruction_kh

    heavy_rain_only = engine.evaluate(
        RiskTier.ADVISORY,
        CropStage.VEGETATIVE,
        rain_7d_mm=210.0,
    )
    assert any(d.action_code == "MULTIDAY_FLOOD_PREPARATION" for d in heavy_rain_only)


def test_volumetric_soil_saturation_threshold_and_khmer_interpolation():
    """FR-02: volumetric saturation >= 42% triggers clause; Khmer interpolates rain & lead time."""
    from mekong_shared.models import CropType

    sat_directives = engine.evaluate(
        RiskTier.ADVISORY,
        CropStage.VEGETATIVE,
        rain_48h_mm=65.0,
        soil_moisture_pct=44.0,
    )
    hold_sat = next(d for d in sat_directives if d.action_code == "HOLD_CHEMICAL_FERTILIZER")
    assert "saturation" in hold_sat.instruction_en.lower()
    assert "65" in hold_sat.instruction_kh
    assert "ឆ្អែត" in hold_sat.instruction_kh

    dry_directives = engine.evaluate(
        RiskTier.ADVISORY,
        CropStage.VEGETATIVE,
        rain_48h_mm=65.0,
        soil_moisture_pct=30.0,
    )
    hold_dry = next(d for d in dry_directives if d.action_code == "HOLD_CHEMICAL_FERTILIZER")
    assert "saturation" not in hold_dry.instruction_en.lower()
    assert "65" in hold_dry.instruction_kh
    assert "ឆ្អែត" not in hold_dry.instruction_kh

    harvest = primary_directive(
        engine.evaluate(RiskTier.WARNING, CropStage.RIPENING, lead_time_hours=48)
    )
    assert "48" in harvest.instruction_kh

    veg = engine.evaluate(
        RiskTier.WARNING,
        CropStage.VEGETATIVE,
        rain_48h_mm=72.0,
        lead_time_hours=18,
        crop_type=CropType.VEGETABLES,
    )
    veg_harvest = next(d for d in veg if d.action_code == "VEGETABLE_EARLY_HARVEST")
    veg_spray = next(d for d in veg if d.action_code == "VEGETABLE_HOLD_SPRAY_AND_MULCH")
    assert "18" in veg_harvest.instruction_kh
    assert "72" in veg_spray.instruction_kh

    live = engine.evaluate(
        RiskTier.DANGER,
        CropStage.RIPENING,
        lead_time_hours=12,
        crop_type=CropType.LIVESTOCK,
    )
    evac = next(d for d in live if d.action_code == "LIVESTOCK_EVACUATE_HIGH_GROUND")
    assert "12" in evac.instruction_kh


def test_flowering_rice_dedicated_directives_on_advisory_warning_danger():
    """FR-02: FLOWERING rice receives dedicated submergence/input-hold directives."""
    adv = engine.evaluate(RiskTier.ADVISORY, CropStage.FLOWERING, rain_48h_mm=10.0)
    adv_codes = [d.action_code for d in adv]
    assert "MONITOR_NORMAL_OPERATIONS" not in adv_codes
    assert any("FLOWERING" in c for c in adv_codes)

    warn = engine.evaluate(RiskTier.WARNING, CropStage.FLOWERING, lead_time_hours=24)
    warn_codes = [d.action_code for d in warn]
    assert any("FLOWERING" in c for c in warn_codes)
    assert "SLUICE_OPEN" in warn_codes
    assert "24" in primary_directive(warn).instruction_en
    assert "24" in primary_directive(warn).instruction_kh

    danger = engine.evaluate(RiskTier.DANGER, CropStage.FLOWERING, lead_time_hours=8)
    danger_codes = [d.action_code for d in danger]
    assert any("FLOWERING" in c for c in danger_codes)
    assert "SLUICE_OPEN" in danger_codes
    assert "PROTECT_ASSETS_HIGH_GROUND" in danger_codes


def test_advisory_never_emits_monitor_normal_operations():
    """FR-02: ADVISORY tier never emits MONITOR_NORMAL_OPERATIONS for any crop or stage."""
    import re
    from mekong_shared.models import CropType

    for stage in CropStage:
        for rain in (0.0, 20.0):
            directives = engine.evaluate(
                RiskTier.ADVISORY, stage, rain_48h_mm=rain, crop_type=CropType.RICE
            )
            assert directives
            assert all(d.action_code != "MONITOR_NORMAL_OPERATIONS" for d in directives), (
                f"ADVISORY rice/{stage} rain={rain} emitted MONITOR_NORMAL_OPERATIONS"
            )
            for d in directives:
                assert not re.search(r"[A-Za-z]", d.instruction_kh)
                assert not re.search(r"[A-Za-z]", d.title_kh)

    for crop_type in (CropType.VEGETABLES, CropType.LIVESTOCK):
        for rain in (0.0, 20.0):
            directives = engine.evaluate(
                RiskTier.ADVISORY,
                CropStage.RIPENING,
                rain_48h_mm=rain,
                crop_type=crop_type,
            )
            assert directives
            assert all(d.action_code != "MONITOR_NORMAL_OPERATIONS" for d in directives), (
                f"ADVISORY {crop_type} rain={rain} emitted MONITOR_NORMAL_OPERATIONS"
            )
            for d in directives:
                assert not re.search(r"[A-Za-z]", d.instruction_kh)
                assert not re.search(r"[A-Za-z]", d.title_kh)


def test_multiday_prep_extends_to_14_days_and_livestock_uses_rain_7d():
    """FR-02: multiday prep covers 3..14 lead days and livestock receives rain_7d_mm."""
    from mekong_shared.models import CropType

    day10 = engine.evaluate(
        RiskTier.NORMAL,
        CropStage.RIPENING,
        forecast_tier=RiskTier.WARNING,
        forecast_lead_days=10,
    )
    assert any(d.action_code == "MULTIDAY_FLOOD_PREPARATION" for d in day10)

    day14 = engine.evaluate(
        RiskTier.NORMAL,
        CropStage.RIPENING,
        forecast_tier=RiskTier.DANGER,
        forecast_lead_days=14,
    )
    assert any(d.action_code == "MULTIDAY_FLOOD_PREPARATION" for d in day14)

    day15 = engine.evaluate(
        RiskTier.NORMAL,
        CropStage.RIPENING,
        forecast_tier=RiskTier.WARNING,
        forecast_lead_days=15,
    )
    assert all(d.action_code != "MULTIDAY_FLOOD_PREPARATION" for d in day15)

    livestock_rain = engine.evaluate(
        RiskTier.NORMAL,
        CropStage.RIPENING,
        crop_type=CropType.LIVESTOCK,
        rain_7d_mm=200.0,
    )
    assert any(d.action_code == "MULTIDAY_FLOOD_PREPARATION" for d in livestock_rain)


def test_stage_for_planting_date_handles_future_dates_cleanly():
    """FR-02: future planting dates (days < 0) return None and are skipped by find_stage_advances."""
    from datetime import date
    from mekong_shared.agronomy import stage_for_planting_date
    from mekong_shared.digest import find_stage_advances
    from mekong_shared.models import CropType, Subscription

    today = date(2026, 10, 16)
    assert stage_for_planting_date(date(2026, 10, 20), today) is None

    subs = [
        Subscription(
            telegram_chat_id="future-none",
            commune_id="080404",
            crop_stage=None,
            crop_type=CropType.RICE,
            planting_date=date(2026, 10, 25),
        ),
        Subscription(
            telegram_chat_id="no-downgrade",
            commune_id="080404",
            crop_stage=CropStage.RIPENING,
            crop_type=CropType.RICE,
            planting_date=date(2026, 9, 6),  # 40d -> VEGETATIVE, must not downgrade
        ),
    ]
    assert find_stage_advances(subs, today) == []


async def test_adk_evaluate_crop_directive_propagates_crop_type(
    repo, settings, make_pipeline, gazetteer
):
    """FR-02: adk_tools.evaluate_crop_directive accepts and forwards crop_type."""
    from datetime import datetime, timezone
    from mekong_shared.adk_tools import AdvisorToolContext, AdvisorTools
    from mekong_shared.models import StationSnapshot
    from mekong_shared.stations import load_stations
    from support import healthy_handlers

    stations = load_stations(str(settings.data_dir))
    await repo.seed_stations(list(stations.values()))
    for cfg in stations.values():
        await repo.save_observation(
            StationSnapshot(
                station_id=cfg.id,
                name=cfg.name_en,
                river=cfg.river,
                level_m=cfg.alarm_stage_m + 0.3,
                alarm_stage_m=cfg.alarm_stage_m,
                flood_stage_m=cfg.flood_stage_m,
                rate_of_rise_m_per_hr=0.0,
                recorded_at=datetime.now(timezone.utc),
            )
        )
    tools = AdvisorTools(AdvisorToolContext(make_pipeline(repo, healthy_handlers())))

    veg = await tools.evaluate_crop_directive("030502", "RIPENING", crop_type="VEGETABLES")
    assert veg["primary_directive"] == "VEGETABLE_EARLY_HARVEST"

    live = await tools.evaluate_crop_directive("030502", "RIPENING", crop_type="LIVESTOCK")
    assert live["primary_directive"] == "LIVESTOCK_PREPARE_RELOCATION"

    bad = await tools.evaluate_crop_directive("030502", "RIPENING", crop_type="BANANAS")
    assert "error" in bad


async def test_switching_rice_to_vegetables_clears_crop_stage_in_all_repos():
    """FR-02: switching RICE (RIPENING) -> VEGETABLES clears crop_stage in Memory/Firestore/Postgres."""
    from datetime import datetime, timezone
    from mekong_shared.memory_repo import MemoryRepository
    from mekong_shared.models import CropType
    from mekong_shared.postgres_repo import PostgresRepository
    from test_firestore_repo import _make_repo

    # 1. MemoryRepository
    mem = MemoryRepository()
    s1 = await mem.upsert_subscription("u1", "080404", "RIPENING", crop_type="RICE")
    assert s1.crop_stage is CropStage.RIPENING
    s2 = await mem.upsert_subscription("u1", "080404", None, crop_type="VEGETABLES")
    assert s2.crop_type is CropType.VEGETABLES
    assert s2.crop_stage is None

    # 2. FirestoreRepository (also preserves subscribed_at on update)
    fs_repo, client = _make_repo()
    fs1 = await fs_repo.upsert_subscription("u1", "080404", "RIPENING", crop_type="RICE")
    orig_ts = datetime(2026, 7, 1, 0, 0, tzinfo=timezone.utc)
    client.store["commune_subscriptions/u1_080404"]["subscribed_at"] = orig_ts
    fs2 = await fs_repo.upsert_subscription("u1", "080404", None, crop_type="VEGETABLES")
    assert fs1.crop_stage is CropStage.RIPENING
    assert fs2.crop_type is CropType.VEGETABLES
    assert fs2.crop_stage is None
    assert fs2.subscribed_at == orig_ts

    # 3. PostgresRepository (verify SQL ON CONFLICT clears crop_stage when crop_type != 'RICE')
    captured: list[tuple[str, tuple]] = []

    class _FakeConn:
        def __init__(self) -> None:
            self.rows: dict[tuple[str, str], dict] = {}

        async def fetchrow(self, sql: str, *args):
            captured.append((sql, args))
            chat_id, commune_id, stage, ctype, pdate = args
            key = (chat_id, commune_id)
            existing = self.rows.get(key)
            if existing is None:
                row = {
                    "id": 1,
                    "telegram_chat_id": chat_id,
                    "commune_id": commune_id,
                    "crop_stage": stage,
                    "crop_type": ctype,
                    "planting_date": pdate,
                    "subscribed_at": datetime.now(timezone.utc),
                    "last_notified_at": None,
                    "last_notified_risk_tier": None,
                }
            else:
                # Simulate the SQL ON CONFLICT semantics faithfully based on whether SQL handles non-RICE
                if "WHEN EXCLUDED.crop_type <> 'RICE' THEN NULL" in " ".join(sql.split()):
                    new_stage = None if ctype != "RICE" else (stage or existing["crop_stage"])
                else:
                    new_stage = stage if stage is not None else existing["crop_stage"]
                row = {
                    **existing,
                    "crop_stage": new_stage,
                    "crop_type": ctype or existing["crop_type"],
                    "planting_date": pdate if pdate is not None else existing["planting_date"],
                }
            self.rows[key] = row
            return row

    class _Acquire:
        def __init__(self, conn) -> None:
            self._conn = conn

        async def __aenter__(self):
            return self._conn

        async def __aexit__(self, *exc):
            return False

    class _FakePool:
        def __init__(self) -> None:
            self.conn = _FakeConn()

        def acquire(self):
            return _Acquire(self.conn)

    pg = PostgresRepository("postgresql://unused")
    pg._pool = _FakePool()  # type: ignore[assignment]
    pg1 = await pg.upsert_subscription("u1", "080404", "RIPENING", crop_type="RICE")
    assert pg1.crop_stage is CropStage.RIPENING
    pg2 = await pg.upsert_subscription("u1", "080404", None, crop_type="VEGETABLES")
    assert pg2.crop_type is CropType.VEGETABLES
    assert pg2.crop_stage is None
    assert "EXCLUDED.crop_type <> 'RICE'" in " ".join(captured[-1][0].split())


def test_unknown_stage_never_gives_harvest_directive():
    """Stage unknown (non-subscriber): no harvest/stage-specific advice at any tier."""
    for tier in (RiskTier.ADVISORY, RiskTier.WARNING, RiskTier.DANGER):
        directives = engine.evaluate(tier, None, rain_48h_mm=65.0, lead_time_hours=24)
        codes = {d.action_code for d in directives}
        assert not any(d.family == "HARVEST" for d in directives), tier
        assert "HOLD_CHEMICAL_FERTILIZER" not in codes
        assert "STAGE_UNKNOWN_PROTECT_AND_MONITOR" in codes
        generic = next(d for d in directives if d.action_code == "STAGE_UNKNOWN_PROTECT_AND_MONITOR")
        assert "crop stage" in generic.instruction_en.lower()
        assert "livestock" in generic.instruction_en.lower()
        assert "ដំណាក់កាល" in generic.instruction_kh


def test_unknown_stage_normal_tier_is_normal_operations():
    directives = engine.evaluate(RiskTier.NORMAL, None)
    assert primary_directive(directives).action_code == "MONITOR_NORMAL_OPERATIONS"
