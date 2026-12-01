"""Agronomic decision engine (FR-04, INV-03, IMP-10).

Deterministic mapping from (risk tier, crop stage, crop type, forecast rain,
multi-day flood outlook) to ordered field directives in Khmer and English.
Strings are stable so tests can assert exact Khmer tokens
(TEST-AGR-01: ប្រមូលផល, TEST-AGR-02: ផ្អាកការបាចជី).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from .models import CropStage, CropType, Directive, RiskTier, Urgency

RAIN_FERTILIZER_HOLD_48H_MM = 50.0
RAIN_PREP_7D_MM = 180.0
SATURATED_SOIL_MOISTURE_PCT = 42.0  # Open-Meteo volumetric m³/m³ × 100
_CAMBODIA_TZ = timezone(timedelta(hours=7))


def cambodia_today() -> date:
    """Current calendar date in Cambodia local time (ICT, UTC+7)."""
    return datetime.now(_CAMBODIA_TZ).date()


def stage_for_planting_date(
    planting_date: date, today: date | None = None
) -> CropStage | None:
    """Map rice planting date to the current growth stage over a 90-120 day cycle.

    - < 0 days (future planting date): None
    - 0-30 days: TILLERING
    - 31-60 days: VEGETATIVE
    - 61-90 days: FLOWERING
    - > 90 days: RIPENING
    """
    ref = today or cambodia_today()
    days = (ref - planting_date).days
    if days < 0:
        return None
    if days <= 30:
        return CropStage.TILLERING
    if days <= 60:
        return CropStage.VEGETATIVE
    if days <= 90:
        return CropStage.FLOWERING
    return CropStage.RIPENING


class AgriDecisionEngine:
    def evaluate(
        self,
        tier: RiskTier,
        crop_stage: CropStage | None,
        *,
        rain_48h_mm: float = 0.0,
        soil_moisture_pct: float | None = None,
        lead_time_hours: int | None = None,
        crop_type: CropType = CropType.RICE,
        rain_7d_mm: float | None = None,
        forecast_tier: RiskTier | None = None,
        forecast_lead_days: int | None = None,
    ) -> list[Directive]:
        if crop_type is CropType.VEGETABLES:
            return self._evaluate_vegetables(
                tier,
                rain_48h_mm=rain_48h_mm,
                lead_time_hours=lead_time_hours,
                rain_7d_mm=rain_7d_mm,
                forecast_tier=forecast_tier,
                forecast_lead_days=forecast_lead_days,
            )
        if crop_type is CropType.LIVESTOCK:
            return self._evaluate_livestock(
                tier,
                lead_time_hours=lead_time_hours,
                rain_7d_mm=rain_7d_mm,
                forecast_tier=forecast_tier,
                forecast_lead_days=forecast_lead_days,
            )

        directives: list[Directive] = []
        saturated = (
            soil_moisture_pct is not None and soil_moisture_pct >= SATURATED_SOIL_MOISTURE_PCT
        )

        # 1) Ripening rice under real flood threat: harvest now (FR-04 / JRN-03).
        if crop_stage is CropStage.RIPENING and tier.at_least(RiskTier.WARNING):
            lead = f" within about {lead_time_hours} hours" if lead_time_hours else ""
            lead_kh = (
                f" ក្នុងរយៈពេលប្រហែល {lead_time_hours} ម៉ោងទៀត" if lead_time_hours else ""
            )
            directives.append(
                Directive(
                    action_code="EMERGENCY_HARVEST_ACCELERATION",
                    family="HARVEST",
                    title_en="Emergency harvest acceleration",
                    title_kh="ប្រមូលផលបន្ទាន់",
                    instruction_en=(
                        f"Harvest ripened rice immediately{lead}, before floodwater reaches the "
                        "fields. Mobilize combine harvesters and hire extra labor now."
                    ),
                    instruction_kh=(
                        f"សូមប្រមូលផលស្រូវទុំជាបន្ទាន់{lead_kh} មុនពេលទឹកជំនន់មកដល់ស្រែ។ "
                        "រៀបចំគ្រឿងចក្រច្រូតកាត់ និងជួលកម្លាំងពលកម្មបន្ថែមឥឡូវនេះ។"
                    ),
                    urgency=Urgency.HIGH,
                    priority=10,
                )
            )

        # 1b) Flowering rice is highly submergence-sensitive (FR-02).
        if crop_stage is CropStage.FLOWERING and tier.at_least(RiskTier.WARNING):
            lead = f" within about {lead_time_hours} hours" if lead_time_hours else ""
            lead_kh = (
                f" ក្នុងរយៈពេលប្រហែល {lead_time_hours} ម៉ោងទៀត" if lead_time_hours else ""
            )
            directives.append(
                Directive(
                    action_code="FLOWERING_SUBMERGENCE_PROTECTION",
                    family="SLUICE_OPEN",
                    title_en="Protect flowering rice from submergence",
                    title_kh="ការពារស្រូវកំពុងចេញផ្កាពីការលិចទឹក",
                    instruction_en=(
                        f"Flowering rice panicles are highly vulnerable to submergence{lead}. "
                        "Reinforce bunds, keep drainage outlets clear so water stays below panicle "
                        "height, and hold all chemical fertilizer or foliar sprays."
                    ),
                    instruction_kh=(
                        f"ស្រូវកំពុងចេញផ្កាងាយរងគ្រោះខ្លាំងពីការលិចទឹក{lead_kh}។ "
                        "សូមពិនិត្យភ្លឺស្រែ បើកផ្លូវបង្ហូរទឹកកុំឱ្យទឹកដក់លិចកួរស្រូវ "
                        "និងផ្អាកការបាចជី ឬបាញ់ថ្នាំបំប៉នទាំងអស់។"
                    ),
                    urgency=Urgency.HIGH,
                    priority=15,
                )
            )
        elif crop_stage is CropStage.FLOWERING and tier is RiskTier.ADVISORY:
            rain_clause_en = (
                f" ({rain_48h_mm:.0f}mm rain forecast in 48h"
                + ("; soil is near saturation" if saturated else "")
                + ")"
                if rain_48h_mm >= RAIN_FERTILIZER_HOLD_48H_MM
                else ""
            )
            rain_clause_kh = (
                f" ដោយព្យាករណ៍មានភ្លៀង {rain_48h_mm:.0f} ម.ម ក្នុង 48 ម៉ោង"
                + (" ហើយដីជិតឆ្អែតទឹក" if saturated else "")
                if rain_48h_mm >= RAIN_FERTILIZER_HOLD_48H_MM
                else ""
            )
            directives.append(
                Directive(
                    action_code="FLOWERING_ADVISORY_INPUT_HOLD",
                    family="FERTILIZER_HOLD",
                    title_en="Hold inputs and protect flowering rice",
                    title_kh="ផ្អាកការបាចជី និងតាមដានស្រូវកំពុងចេញផ្កា",
                    instruction_en=(
                        f"Flood advisory is active during rice flowering{rain_clause_en}. "
                        "Hold top-dress fertilizer and foliar sprays, inspect paddy bunds, "
                        "and keep field drainage channels clear."
                    ),
                    instruction_kh=(
                        f"មានសារប្រុងប្រយ័ត្នទឹកជំនន់ខណៈស្រូវកំពុងចេញផ្កា{rain_clause_kh}។ "
                        "សូមផ្អាកការបាចជី និងបាញ់ថ្នាំបំប៉ន ពិនិត្យភ្លឺស្រែ និងសម្អាតប្រឡាយបង្ហូរទឹក។"
                    ),
                    urgency=Urgency.MEDIUM,
                    priority=20,
                )
            )

        # 2) Heavy rain on young rice: fertilizer would be washed away (AC-05).
        if rain_48h_mm >= RAIN_FERTILIZER_HOLD_48H_MM and crop_stage in (
            CropStage.TILLERING,
            CropStage.VEGETATIVE,
        ):
            sat_kh = " ហើយដីជិតឆ្អែតទឹករួចហើយ" if saturated else ""
            directives.append(
                Directive(
                    action_code="HOLD_CHEMICAL_FERTILIZER",
                    family="FERTILIZER_HOLD",
                    title_en="Hold chemical fertilizer application",
                    title_kh="ផ្អាកការបាចជី",
                    instruction_en=(
                        f"Do not apply chemical fertilizer: {rain_48h_mm:.0f}mm of rain is forecast "
                        "in the next 48 hours and will wash the fertilizer away"
                        + (" (soil is already near saturation)." if saturated else ".")
                    ),
                    instruction_kh=(
                        f"សូមផ្អាកការបាចជីគីមីទាំងអស់ ព្រោះព្យាករណ៍មានភ្លៀងធ្ងន់ {rain_48h_mm:.0f} ម.ម "
                        f"ក្នុងរយៈពេល 48 ម៉ោង{sat_kh} ដែលនឹងលាងជីទៅអស់ ហើយអ្នកនឹងខាតបង់លុយដោយឥតប្រយោជន៍។"
                    ),
                    urgency=Urgency.HIGH if tier.at_least(RiskTier.WARNING) else Urgency.MEDIUM,
                    priority=20,
                )
            )

        # 3) Water is coming to the fields: prepare drainage infrastructure.
        if tier.at_least(RiskTier.WARNING):
            directives.append(
                Directive(
                    action_code="SLUICE_OPEN",
                    family="SLUICE_OPEN",
                    title_en="Prepare sluice gates and field drainage",
                    title_kh="បើកទ្វារទឹក និងរំដោះទឹកចេញពីស្រែ",
                    instruction_en=(
                        "Open sluice gates and clear drainage channels so rising water can flow "
                        "out of the paddy. Check that gates operate freely before the crest."
                    ),
                    instruction_kh=(
                        "សូមបើកទ្វារទឹក និងសម្អាតប្រឡាយចេញទឹក ដើម្បីឱ្យទឹកហូរចេញពីស្រែបាន។ "
                        "ត្រួតពិនិត្យទ្វារទឹកឱ្យដំណើរការល្អ មុនពេលទឹកឡើងកំពូល។"
                    ),
                    urgency=Urgency.HIGH if tier is RiskTier.DANGER else Urgency.MEDIUM,
                    priority=30,
                )
            )

        # 3b) Proactive 3-14 day early preparation when multi-day flood/rain is forecast.
        prep = self._multiday_prep_directive(
            forecast_tier=forecast_tier,
            forecast_lead_days=forecast_lead_days,
            rain_7d_mm=rain_7d_mm,
            crop_type=CropType.RICE,
        )
        if prep is not None:
            directives.append(prep)

        # 3c) Advisory watch directives: ADVISORY never falls back to MONITOR_NORMAL_OPERATIONS.
        if tier is RiskTier.ADVISORY:
            if crop_stage is CropStage.RIPENING:
                directives.append(
                    Directive(
                        action_code="ADVISORY_PREPARE_HARVEST",
                        family="HARVEST",
                        title_en="Prepare harvesters and monitor rising water",
                        title_kh="ត្រៀមគ្រឿងចក្រច្រូតកាត់ និងតាមដានកម្រិតទឹក",
                        instruction_en=(
                            "Flood advisory is active: line up combine harvesters and labor, "
                            "check field drainage outlets, and watch daily water updates in case "
                            "early harvest is needed."
                        ),
                        instruction_kh=(
                            "មានសារប្រុងប្រយ័ត្នទឹកជំនន់៖ សូមត្រៀមគ្រឿងចក្រច្រូតកាត់ និងកម្លាំងពលកម្មទុកជាមុន "
                            "ពិនិត្យប្រឡាយបង្ហូរទឹក និងតាមដានព័ត៌មានទឹកប្រចាំថ្ងៃ។"
                        ),
                        urgency=Urgency.LOW,
                        priority=50,
                    )
                )
            elif crop_stage in (CropStage.TILLERING, CropStage.VEGETATIVE):
                directives.append(
                    Directive(
                        action_code="ADVISORY_WATCH_FIELD_DRAINS",
                        family="MONITOR",
                        title_en="Inspect field drains and monitor rising water",
                        title_kh="ពិនិត្យប្រឡាយបង្ហូរទឹក និងតាមដានកម្រិតទឹក",
                        instruction_en=(
                            "Flood advisory is active: clear field drainage channels, check paddy "
                            "bunds, and follow daily river and rain updates before scheduling field inputs."
                        ),
                        instruction_kh=(
                            "មានសារប្រុងប្រយ័ត្នទឹកជំនន់៖ សូមសម្អាតប្រឡាយបង្ហូរទឹក ពិនិត្យភ្លឺស្រែ "
                            "និងតាមដានព័ត៌មានទឹក និងភ្លៀងប្រចាំថ្ងៃមុនពេលដាក់ជី ឬថ្នាំ។"
                        ),
                        urgency=Urgency.LOW,
                        priority=50,
                    )
                )

        # 3d) Stage unknown (e.g. a non-subscriber): stage-specific advice such as
        # emergency harvest could harm seedlings, so give only conservative,
        # stage-agnostic actions and ask the farmer to set their stage.
        if crop_stage is None and tier.at_least(RiskTier.ADVISORY):
            directives.append(self._stage_unknown_directive(tier))

        # 4) Danger: protect movable assets and livestock.
        if tier is RiskTier.DANGER:
            directives.append(self._protect_assets_directive())

        # 5) Nothing urgent (NORMAL tier): confirm normal operations are safe (AC-02).
        if not directives:
            directives.append(self._normal_operations_directive())

        return sorted(directives, key=lambda d: d.priority)

    def _evaluate_vegetables(
        self,
        tier: RiskTier,
        *,
        rain_48h_mm: float = 0.0,
        lead_time_hours: int | None = None,
        rain_7d_mm: float | None = None,
        forecast_tier: RiskTier | None = None,
        forecast_lead_days: int | None = None,
    ) -> list[Directive]:
        directives: list[Directive] = []
        if tier.at_least(RiskTier.WARNING):
            lead = f" within about {lead_time_hours} hours" if lead_time_hours else ""
            lead_kh = (
                f" ក្នុងរយៈពេលប្រហែល {lead_time_hours} ម៉ោងទៀត" if lead_time_hours else ""
            )
            directives.append(
                Directive(
                    action_code="VEGETABLE_EARLY_HARVEST",
                    family="HARVEST",
                    title_en="Harvest market-ready vegetables early",
                    title_kh="ប្រមូលផលបន្លែទាន់ពេលមុនទឹកឡើង",
                    instruction_en=(
                        f"Harvest mature riverbank vegetables immediately{lead} before beds "
                        "submerge. Store produce above flood level and prepare for early market sale."
                    ),
                    instruction_kh=(
                        f"សូមប្រមូលផលបន្លែដែលគ្រប់អាយុនៅតាមមាត់ទន្លេជាបន្ទាន់{lead_kh} មុនពេលទឹកលិចរង។ "
                        "រក្សាទុកផលិតផលនៅទីខ្ពស់ និងរៀបចំលក់ឱ្យទាន់ពេល។"
                    ),
                    urgency=Urgency.HIGH,
                    priority=10,
                )
            )
            directives.append(
                Directive(
                    action_code="VEGETABLE_RAISED_BED_DRAINAGE",
                    family="SLUICE_OPEN",
                    title_en="Clear raised-bed drainage trenches",
                    title_kh="សម្អាតប្រឡាយបង្ហូរទឹកតាមរងបន្លែ",
                    instruction_en=(
                        "Deepen drainage furrows between raised beds and lift irrigation pumps "
                        "and seedlings onto higher ground."
                    ),
                    instruction_kh=(
                        "សូមជីកបង្ហូរទឹកតាមចន្លោះរងបន្លែឱ្យជ្រៅ និងលើកម៉ាស៊ីនបូមទឹក "
                        "ព្រមទាំងកូនបន្លែទៅទីទួលខ្ពស់។"
                    ),
                    urgency=Urgency.HIGH if tier is RiskTier.DANGER else Urgency.MEDIUM,
                    priority=25,
                )
            )
        if rain_48h_mm >= RAIN_FERTILIZER_HOLD_48H_MM:
            directives.append(
                Directive(
                    action_code="VEGETABLE_HOLD_SPRAY_AND_MULCH",
                    family="FERTILIZER_HOLD",
                    title_en="Delay foliar inputs and protect beds from heavy rain",
                    title_kh="ផ្អាកការបាចជី និងការពាររងបន្លែពីភ្លៀងធ្ងន់",
                    instruction_en=(
                        f"Hold fertilizer and foliar sprays ({rain_48h_mm:.0f}mm rain forecast "
                        "in 48h) and secure plastic mulch or shade netting over fragile seedlings."
                    ),
                    instruction_kh=(
                        f"សូមផ្អាកការបាចជី និងការបាញ់ថ្នាំបំប៉ន ព្រោះព្យាករណ៍មានភ្លៀងធ្ងន់ {rain_48h_mm:.0f} ម.ម "
                        "ក្នុង 48 ម៉ោងខាងមុខ ហើយគ្របការពារកូនបន្លែឱ្យបានល្អ។"
                    ),
                    urgency=Urgency.MEDIUM,
                    priority=20,
                )
            )
        if tier is RiskTier.ADVISORY:
            directives.append(
                Directive(
                    action_code="VEGETABLE_ADVISORY_WATCH",
                    family="MONITOR",
                    title_en="Inspect vegetable bed drainage and watch river levels",
                    title_kh="ពិនិត្យប្រឡាយរងបន្លែ និងតាមដានកម្រិតទឹក",
                    instruction_en=(
                        "Flood advisory is active: clear furrows between raised beds, prepare "
                        "high-ground space for seedlings and pumps, and monitor updates closely."
                    ),
                    instruction_kh=(
                        "មានសារប្រុងប្រយ័ត្នទឹកជំនន់៖ សូមសម្អាតចន្លោះរងបន្លែ ត្រៀមទីខ្ពស់សម្រាប់ទុកកូនបន្លែ "
                        "និងម៉ាស៊ីនបូមទឹក ព្រមទាំងតាមដានព័ត៌មានទឹកជាប្រចាំ។"
                    ),
                    urgency=Urgency.LOW,
                    priority=50,
                )
            )
        prep = self._multiday_prep_directive(
            forecast_tier=forecast_tier,
            forecast_lead_days=forecast_lead_days,
            rain_7d_mm=rain_7d_mm,
            crop_type=CropType.VEGETABLES,
        )
        if prep is not None:
            directives.append(prep)
        if tier is RiskTier.DANGER:
            directives.append(self._protect_assets_directive())
        if not directives:
            directives.append(self._normal_operations_directive())
        return sorted(directives, key=lambda d: d.priority)

    def _evaluate_livestock(
        self,
        tier: RiskTier,
        *,
        lead_time_hours: int | None = None,
        rain_7d_mm: float | None = None,
        forecast_tier: RiskTier | None = None,
        forecast_lead_days: int | None = None,
    ) -> list[Directive]:
        directives: list[Directive] = []
        if tier is RiskTier.DANGER:
            lead = f" within {lead_time_hours} hours" if lead_time_hours else ""
            lead_kh = f" ក្នុងរយៈពេល {lead_time_hours} ម៉ោងទៀត" if lead_time_hours else ""
            directives.append(
                Directive(
                    action_code="LIVESTOCK_EVACUATE_HIGH_GROUND",
                    family="MONITOR",
                    title_en="Evacuate livestock to safe mounds immediately",
                    title_kh="ជម្លៀសសត្វពាហនៈទៅទីទួលសុវត្ថិភាពជាបន្ទាន់",
                    instruction_en=(
                        f"Move cattle, buffalo, pigs, and poultry to designated high-ground "
                        f"mounds immediately{lead}. Keep veterinary kits and clean drinking water ready."
                    ),
                    instruction_kh=(
                        f"សូមជម្លៀសគោ ក្របី ជ្រូក និងបសុបក្សីទៅទីទួលសុវត្ថិភាពជាបន្ទាន់{lead_kh}។ "
                        "ត្រៀមថ្នាំសត្វ និងទឹកស្អាតសម្រាប់សត្វផឹកឱ្យបានគ្រប់គ្រាន់។"
                    ),
                    urgency=Urgency.HIGH,
                    priority=10,
                )
            )
        elif tier is RiskTier.WARNING:
            directives.append(
                Directive(
                    action_code="LIVESTOCK_PREPARE_RELOCATION",
                    family="MONITOR",
                    title_en="Prepare livestock relocation and stockpile fodder",
                    title_kh="ត្រៀមផ្លាស់ទីសត្វពាហនៈ និងស្តុកចំណីសត្វ",
                    instruction_en=(
                        "Identify safe high-ground shelter routes for livestock, stockpile dry "
                        "straw and feed above flood level, and check boat or cart transport."
                    ),
                    instruction_kh=(
                        "សូមត្រៀមផ្លូវផ្លាស់ទីសត្វពាហនៈទៅទីទួលខ្ពស់ ស្តុកចំបើង និងចំណីស្ងួតនៅទីខ្ពស់ "
                        "ព្រមទាំងពិនិត្យមធ្យោបាយដឹកជញ្ជូនទុកជាមុន។"
                    ),
                    urgency=Urgency.HIGH,
                    priority=15,
                )
            )
        elif tier is RiskTier.ADVISORY:
            directives.append(
                Directive(
                    action_code="LIVESTOCK_ADVISORY_WATCH",
                    family="MONITOR",
                    title_en="Check livestock shelter routes and dry fodder stock",
                    title_kh="ពិនិត្យផ្លូវផ្លាស់ទីសត្វ និងត្រៀមចំណីស្ងួត",
                    instruction_en=(
                        "Flood advisory is active: inspect high-ground relocation routes, verify "
                        "dry fodder and clean water reserves, and monitor river alerts daily."
                    ),
                    instruction_kh=(
                        "មានសារប្រុងប្រយ័ត្នទឹកជំនន់៖ សូមពិនិត្យផ្លូវផ្លាស់ទីសត្វទៅទីទួលខ្ពស់ "
                        "ត្រួតពិនិត្យចំណីស្ងួត និងទឹកស្អាតបម្រុង ព្រមទាំងតាមដានការជូនដំណឹងប្រចាំថ្ងៃ។"
                    ),
                    urgency=Urgency.LOW,
                    priority=50,
                )
            )
        if tier.at_least(RiskTier.WARNING):
            directives.append(
                Directive(
                    action_code="LIVESTOCK_SECURE_SHELTER_AND_WATER",
                    family="MONITOR",
                    title_en="Secure pens and store clean drinking water",
                    title_kh="ពង្រឹងទ្រុងសត្វ និងស្តុកទឹកស្អាត",
                    instruction_en=(
                        "Elevate poultry coops, disconnect low electrical lines in barns, and "
                        "store clean drinking water to prevent waterborne livestock disease."
                    ),
                    instruction_kh=(
                        "សូមលើកទ្រុងបសុបក្សីឱ្យខ្ពស់ ផ្តាច់ខ្សែភ្លើងនៅទីទាប និងស្តុកទឹកស្អាត "
                        "ដើម្បីការពារជំងឺសត្វឆ្លងតាមទឹក។"
                    ),
                    urgency=Urgency.MEDIUM,
                    priority=25,
                )
            )
        prep = self._multiday_prep_directive(
            forecast_tier=forecast_tier,
            forecast_lead_days=forecast_lead_days,
            rain_7d_mm=rain_7d_mm,
            crop_type=CropType.LIVESTOCK,
        )
        if prep is not None:
            directives.append(prep)
        if not directives:
            directives.append(self._normal_operations_directive())
        return sorted(directives, key=lambda d: d.priority)

    @staticmethod
    def _multiday_prep_directive(
        *,
        forecast_tier: RiskTier | None,
        forecast_lead_days: int | None,
        rain_7d_mm: float | None,
        crop_type: CropType,
    ) -> Directive | None:
        has_multiday_alert = (
            forecast_tier is not None
            and forecast_tier.at_least(RiskTier.WARNING)
            and forecast_lead_days is not None
            and 3 <= forecast_lead_days <= 14
        )
        has_heavy_7d_rain = rain_7d_mm is not None and rain_7d_mm >= RAIN_PREP_7D_MM
        if not has_multiday_alert and not has_heavy_7d_rain:
            return None

        days_txt = f"{forecast_lead_days}" if forecast_lead_days is not None else "3-14"
        if has_multiday_alert and forecast_tier is not None:
            reason_en = f"{forecast_tier.value} flood conditions are forecast in {days_txt} days"
            reason_kh = f"ព្យាករណ៍ថានឹងមានកម្រិត {forecast_tier.label_kh} ក្នុងរយៈពេល {days_txt} ថ្ងៃខាងមុខ"
            urgency = Urgency.HIGH if forecast_tier is RiskTier.DANGER else Urgency.MEDIUM
        else:
            reason_en = f"heavy 7-day rainfall ({rain_7d_mm:.0f}mm) is forecast"
            reason_kh = f"ព្យាករណ៍ភ្លៀងធ្ងន់ 7 ថ្ងៃ ({rain_7d_mm:.0f} ម.ម)"
            urgency = Urgency.MEDIUM

        if crop_type is CropType.LIVESTOCK:
            action_en = "Pre-stage dry fodder on high ground and coordinate evacuation routes early."
            action_kh = "សូមត្រៀមចំណីស្ងួតនៅទីខ្ពស់ និងរៀបចំផ្លូវជម្លៀសសត្វទុកជាមុន។"
        else:
            action_en = (
                "Pre-book harvesters or labor, clear field drains, and move stored seed "
                "and fertilizer above flood level."
            )
            action_kh = (
                "សូមកក់គ្រឿងចក្រច្រូតកាត់ សម្អាតប្រឡាយបង្ហូរទឹក និងផ្លាស់គ្រាប់ពូជ ព្រមទាំងជី "
                "ទៅទីខ្ពស់ទុកជាមុន។"
            )

        return Directive(
            action_code="MULTIDAY_FLOOD_PREPARATION",
            family="MONITOR",
            title_en="Start early multi-day flood preparation",
            title_kh="រៀបចំទប់ទល់ទឹកជំនន់ជាមុន",
            instruction_en=f"Early outlook: {reason_en}. {action_en}",
            instruction_kh=f"ការព្យាករណ៍ជាមុន៖ {reason_kh}។ {action_kh}",
            urgency=urgency,
            priority=35,
        )

    @staticmethod
    def _protect_assets_directive() -> Directive:
        return Directive(
            action_code="PROTECT_ASSETS_HIGH_GROUND",
            family="MONITOR",
            title_en="Move assets and livestock to high ground",
            title_kh="ផ្លាស់ទ្រព្យសម្បត្តិ និងសត្វទៅទីទួលខ្ពស់",
            instruction_en=(
                "Move stored seed, fertilizer, fuel, and machinery to higher ground and "
                "prepare livestock for relocation. Follow commune committee instructions."
            ),
            instruction_kh=(
                "សូមផ្លាស់គ្រាប់ពូជ ជី ប្រេង និងគ្រឿងចក្រ ទៅទីទួលខ្ពស់។ "
                "ត្រៀមផ្លាស់សត្វពាហនៈ និងគោរពតាមការណែនាំរបស់គណៈកម្មការឃុំ។"
            ),
            urgency=Urgency.HIGH,
            priority=40,
        )

    @staticmethod
    def _stage_unknown_directive(tier: RiskTier) -> Directive:
        return Directive(
            action_code="STAGE_UNKNOWN_PROTECT_AND_MONITOR",
            family="MONITOR",
            title_en="Protect seed and inputs, watch the water",
            title_kh="ការពារគ្រាប់ពូជ និងជី ហើយតាមដានកម្រិតទឹក",
            instruction_en=(
                "Move stored seed, fertilizer and fuel above flood level, prepare to move "
                "livestock and equipment to high ground, and follow daily water updates. "
                "Your crop stage is not set, so field-specific advice is withheld: "
                "subscribe and choose your crop stage for tailored actions."
            ),
            instruction_kh=(
                "សូមលើកគ្រាប់ពូជ ជី និងប្រេង ទុកលើទីខ្ពស់ផុតពីទឹកជំនន់ ត្រៀមផ្លាស់សត្វ "
                "និងគ្រឿងចក្រទៅទីទួលខ្ពស់ ហើយតាមដានព័ត៌មានទឹកប្រចាំថ្ងៃ។ "
                "អ្នកមិនទាន់កំណត់ដំណាក់កាលដំណាំទេ ដូច្នេះមិនទាន់មានការណែនាំតាមស្រែ៖ "
                "សូមចុះឈ្មោះ និងជ្រើសដំណាក់កាលដំណាំ ដើម្បីទទួលការណែនាំត្រឹមត្រូវ។"
            ),
            urgency=Urgency.MEDIUM if tier.at_least(RiskTier.WARNING) else Urgency.LOW,
            priority=35,
        )

    @staticmethod
    def _normal_operations_directive() -> Directive:
        return Directive(
            action_code="MONITOR_NORMAL_OPERATIONS",
            family="MONITOR",
            title_en="Continue normal farming operations",
            title_kh="បន្តការងារកសិកម្មធម្មតា",
            instruction_en=(
                "River levels are within the normal range for your area. Normal planting, "
                "fertilizing, and harvesting activities are safe to proceed."
            ),
            instruction_kh=(
                "កម្រិតទឹកទន្លេស្ថិតក្នុងកម្រិតធម្មតា។ "
                "លោកអ្នកអាចបន្តការងារកសិកម្មធម្មតាបានដោយសុវត្ថិភាព។"
            ),
            urgency=Urgency.INFO,
            priority=90,
        )


def primary_directive(directives: list[Directive]) -> Directive:
    return min(directives, key=lambda d: d.priority)
