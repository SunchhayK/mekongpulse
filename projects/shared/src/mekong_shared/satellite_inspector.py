"""Gemini multimodal second opinion on Sentinel-1 flood imagery for a commune.

Gemini looks at the dry-season baseline and the latest Sentinel-1 radar pass
(``EarthEngineService.get_flood_thumbnails``) next to the deterministic Earth
Engine numbers and the official risk tier, and answers in strict JSON whether
the radar agrees with that tier.

The opinion is advisory. It never changes the risk tier, and any failure (no
radar pass, no thumbnails, no Gemini config, provider error, invalid JSON)
degrades to ``agreement="inconclusive"`` instead of raising. Successful
opinions are cached in the ``StateStore`` per commune, radar date, and tier.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .earth_engine import EarthEngineService, FloodThumbnails, SatelliteStats
from .logging_utils import log_event
from .model_rotation import create_genai_client, rotator_for
from .models import CommuneRisk, RiskTier
from .pipeline import Pipeline

log = logging.getLogger("mekongpulse.satellite_inspector")

Agreement = Literal[
    "consistent", "more_water_than_predicted", "less_water_than_predicted", "inconclusive"
]
Confidence = Literal["low", "medium", "high"]

OPINION_CACHE_TTL_SECONDS = 7 * 24 * 3600  # keyed by radar date, so long-lived is safe
_KHMER_RE = re.compile(r"[ក-៿]")
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$")

INSPECTOR_INSTRUCTION = """You are a flood-mapping analyst giving a SECOND OPINION on Sentinel-1 radar
images of one Cambodian commune. You never set or change the official risk level; you only
say whether the radar images agree with it.

How to read the images: both are Sentinel-1 C-band VV backscatter of the same rectangle
(the commune's bounding box, north up), rendered with the same stretch (-25 dB black to
0 dB white). Open water and flooded fields are smooth and look dark or black; dry land,
crops, trees and buildings look grey to bright. Rivers and permanent lakes are dark in both.

Task: compare image 2 (recent pass) with image 1 (dry-season baseline) and decide whether
the change in dark water area matches the official risk tier and the deterministic numbers.
The tier comes from river gauges and forecasts, so water on the ground can lag it by hours
to days; flag a mismatch only when the difference is clear.
- "consistent": the visible change in water fits the official tier and the numbers.
- "more_water_than_predicted": clearly more new water than the tier implies (for example
  widespread new flooding while the tier is NORMAL or ADVISORY).
- "less_water_than_predicted": clearly less new water than the tier implies (for example
  little or no new water while the tier is WARNING or DANGER).
- "inconclusive": the images are blank, noisy, cut off, or you are unsure.
Prefer "inconclusive" to guessing. Do not invent place names, readings, or dates.

Return ONLY one JSON object with exactly these keys:
{"agreement": "consistent" | "more_water_than_predicted" | "less_water_than_predicted" | "inconclusive",
 "observed_change_summary_en": "at most 2 plain English sentences on what changed between the images",
 "observed_change_summary_kh": "the same summary in plain Khmer script, no English words",
 "confidence": "low" | "medium" | "high",
 "caveats": ["up to 3 short English caveats"]}"""

_INCONCLUSIVE_EN = "No Gemini second opinion is available; rely on the official risk level."
_INCONCLUSIVE_KH = "មិនទាន់មានមតិទីពីរពី Gemini ទេ។ សូមប្រើកម្រិតហានិភ័យផ្លូវការ។"


class SatelliteOpinion(BaseModel):
    """Advisory radar second opinion; ``official_risk_tier`` is echoed, never changed."""

    commune_code: str
    agreement: Agreement
    observed_change_summary_en: str
    observed_change_summary_kh: str
    confidence: Confidence
    caveats: list[str] = Field(default_factory=list)
    official_risk_tier: RiskTier | None = None
    sar_scene_date: str | None = None
    baseline_label: str | None = None
    model: str | None = None  # None: no model opinion (inconclusive fallback)
    cached: bool = False
    generated_at: datetime


class _ModelVerdict(BaseModel):
    """The exact JSON contract Gemini must return."""

    model_config = ConfigDict(extra="ignore")

    agreement: Agreement
    observed_change_summary_en: str = Field(min_length=1, max_length=600)
    observed_change_summary_kh: str = Field(min_length=1, max_length=900)
    confidence: Confidence
    caveats: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("observed_change_summary_kh")
    @classmethod
    def _must_be_khmer(cls, value: str) -> str:
        if not _KHMER_RE.search(value):
            raise ValueError("Khmer summary contains no Khmer script")
        return value


def _fmt(value: float | None, unit: str) -> str:
    return f"{value}{unit}" if value is not None else "unknown"


def _prompt(
    risk: CommuneRisk,
    stats: SatelliteStats,
    thumbs: FloodThumbnails,
) -> str:
    lead = f"{risk.lead_time_hours} h" if risk.lead_time_hours is not None else "none"
    forecast = risk.forecast_tier.value if risk.forecast_tier else "unknown"
    return (
        f"Commune: {risk.commune_name_en} ({risk.commune_code})"
        f"{', ' + risk.province if risk.province else ''}, Cambodia.\n"
        f"Official risk tier (deterministic engine; you cannot change it): {risk.tier.value}; "
        f"reason: {risk.reason.value}; water arrival lead time: {lead}; "
        f"7-day forecast tier: {forecast}; data confidence: {risk.confidence_level or 'unknown'}"
        f"{'; telemetry estimated from fallback data' if risk.estimated else ''}.\n"
        "Earth Engine deterministic radar numbers (threshold classifier: VV below -16 dB "
        "and more than 2.5 dB darker than the baseline, permanent water excluded):\n"
        f"- newly flooded area: {_fmt(stats.flooded_area_km2, ' km²')} "
        f"({_fmt(stats.flooded_area_pct, '%')} of the commune)\n"
        f"- permanent water (JRC occurrence >= 75%): {_fmt(stats.permanent_water_km2, ' km²')} "
        f"({_fmt(stats.permanent_water_pct, '%')})\n"
        f"- commune area: {_fmt(stats.total_area_km2, ' km²')}; recent radar pass: "
        f"{stats.sar_scene_date} ({stats.sar_scene_count} scene(s) in window)\n"
        f"Image 1 is the baseline ({thumbs.baseline_label}). "
        f"Image 2 is the recent pass ({thumbs.recent_date or stats.sar_scene_date})."
    )


def _response_text(response) -> str:
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return ""
    parts = getattr(getattr(candidates[0], "content", None), "parts", None) or []
    return "".join(part.text for part in parts if getattr(part, "text", None)).strip()


def _parse_verdict(text: str) -> _ModelVerdict:
    """Strict JSON -> verdict; raises ValueError/ValidationError on any deviation."""
    payload = json.loads(_FENCE_RE.sub("", text.strip()))
    if not isinstance(payload, dict):
        raise ValueError("model returned a non-object JSON value")
    return _ModelVerdict.model_validate(payload)


class SatelliteInspector:
    """Asks Gemini whether Sentinel-1 radar agrees with a commune's official tier."""

    def __init__(
        self,
        pipeline: Pipeline,
        earth_engine: EarthEngineService,
        *,
        client=None,
    ) -> None:
        self._pipeline = pipeline
        self._earth_engine = earth_engine
        self._client = client

    async def inspect(self, commune_code: str) -> SatelliteOpinion:
        """Second opinion for one commune. Raises only CommuneNotFound."""
        gazetteer = self._pipeline.gazetteer
        state = await self._earth_engine.get_commune_satellite(gazetteer, commune_code)
        stats = state.stats
        risk: CommuneRisk | None = None
        try:
            risk = await self._pipeline.repo.get_commune_risk(commune_code)
            if state.gee_status != "ready" or stats is None or not stats.sar_scene_date:
                return self._inconclusive(
                    commune_code, risk, stats, "No recent Sentinel-1 radar pass is available."
                )
            if risk is None:
                return self._inconclusive(
                    commune_code, risk, stats, "No official risk assessment is stored yet."
                )

            store = self._pipeline.state_store
            cache_key = f"gemini_sat:{commune_code}:{stats.sar_scene_date}:{risk.tier.value}"
            cached = await store.get_json(cache_key) if store is not None else None
            if isinstance(cached, dict):
                try:
                    return SatelliteOpinion.model_validate(cached).model_copy(
                        update={"cached": True}
                    )
                except ValidationError:
                    pass

            settings = self._pipeline.settings
            if not settings.has_gemini:
                return self._inconclusive(
                    commune_code, risk, stats, "Gemini is not configured on this server."
                )
            thumbs = await self._earth_engine.get_flood_thumbnails(gazetteer, commune_code)
            if thumbs is None:
                return self._inconclusive(
                    commune_code, risk, stats, "Earth Engine radar thumbnails are unavailable."
                )

            verdict, model = await self._ask_gemini(_prompt(risk, stats, thumbs), thumbs)
            opinion = SatelliteOpinion(
                commune_code=commune_code,
                agreement=verdict.agreement,
                observed_change_summary_en=verdict.observed_change_summary_en.strip(),
                observed_change_summary_kh=verdict.observed_change_summary_kh.strip(),
                confidence=verdict.confidence,
                caveats=[c.strip() for c in verdict.caveats if c and c.strip()][:5],
                official_risk_tier=risk.tier,
                sar_scene_date=stats.sar_scene_date,
                baseline_label=thumbs.baseline_label,
                model=model,
                generated_at=datetime.now(timezone.utc),
            )
            if store is not None:
                await store.set_json(
                    cache_key,
                    opinion.model_dump(mode="json"),
                    ttl_seconds=OPINION_CACHE_TTL_SECONDS,
                )
            log_event(
                log,
                "SATELLITE_OPINION_COMPUTED",
                commune=commune_code,
                agreement=opinion.agreement,
                confidence=opinion.confidence,
                tier=risk.tier.value,
                sar_date=stats.sar_scene_date,
                model=model,
            )
            return opinion
        except Exception as exc:  # noqa: BLE001 - a second opinion must never break callers
            log_event(
                log,
                "SATELLITE_OPINION_FAILED",
                commune=commune_code,
                error=f"{type(exc).__name__}: {str(exc)[:200]}",
            )
            return self._inconclusive(
                commune_code,
                risk,
                stats,
                f"Gemini second opinion failed ({type(exc).__name__}).",
            )

    async def _ask_gemini(
        self, prompt: str, thumbs: FloodThumbnails
    ) -> tuple[_ModelVerdict, str]:
        settings = self._pipeline.settings
        if self._client is None:
            self._client = create_genai_client(settings)
        rotator = rotator_for(settings.gemini_model_chain, state_store=self._pipeline.state_store)
        contents = [
            {
                "role": "user",
                "parts": [
                    {"text": "Image 1: dry-season baseline."},
                    {"inline_data": {"mime_type": "image/png", "data": thumbs.baseline_png}},
                    {"text": "Image 2: recent radar pass."},
                    {"inline_data": {"mime_type": "image/png", "data": thumbs.recent_png}},
                    {"text": prompt},
                ],
            }
        ]
        config = {
            "temperature": 0.1,
            "system_instruction": INSPECTOR_INSTRUCTION,
            "response_mime_type": "application/json",
        }
        last_error: BaseException | None = None
        for model in await rotator.ordered_async():
            try:
                response = await asyncio.to_thread(
                    self._client.models.generate_content,
                    model=model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:  # noqa: BLE001 - provider failure, rotate
                if not rotator.should_rotate(exc):
                    raise
                await rotator.mark_failed_async(model, exc)
                last_error = exc
                continue
            await rotator.mark_ok_async(model)
            return _parse_verdict(_response_text(response)), model
        raise last_error or RuntimeError("No Gemini model configured")

    @staticmethod
    def _inconclusive(
        commune_code: str,
        risk: CommuneRisk | None,
        stats: SatelliteStats | None,
        reason: str,
    ) -> SatelliteOpinion:
        return SatelliteOpinion(
            commune_code=commune_code,
            agreement="inconclusive",
            observed_change_summary_en=_INCONCLUSIVE_EN,
            observed_change_summary_kh=_INCONCLUSIVE_KH,
            confidence="low",
            caveats=[reason],
            official_risk_tier=risk.tier if risk is not None else None,
            sar_scene_date=stats.sar_scene_date if stats is not None else None,
            generated_at=datetime.now(timezone.utc),
        )
