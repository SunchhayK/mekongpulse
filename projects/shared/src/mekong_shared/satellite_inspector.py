"""Blind Gemini multimodal second opinion on Sentinel-1 flood imagery for a commune.

Stage 1 (blind vision): Gemini sees only the dry-season baseline and the recent
Sentinel-1 VV pass (``EarthEngineService.get_flood_thumbnails``) plus neutral
context (commune name/code/province, area, baseline label, pass date). It is
never shown the official tier, its reason/lead time, or the Earth Engine
flooded-area numbers, so it cannot anchor on them. It returns a strict JSON
description of the visible new water (temperature 0).

Stage 2 (deterministic): ``reconcile_blind_verdict`` compares that extent with
the official tier (or an officer ``replay_tier``) to produce ``agreement``.
Post-monsoon recession scenes (Nov-Jan, non-rising gauge) are withheld from
"more water" mismatches because receding floodwater is expected then.

The opinion is advisory. It never changes the risk tier, and any failure (no
radar pass, no thumbnails, no Gemini config, provider error, invalid JSON)
degrades to ``agreement="inconclusive"`` instead of raising. The tier-free
blind verdict is cached per commune and radar date; reconciliation reruns on
every read so a tier change never serves a stale agreement.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import date, datetime, timezone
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
FloodExtent = Literal["none", "localized", "moderate", "widespread", "inconclusive"]
NewWaterBand = Literal["0-2%", "2-10%", "10-25%", ">25%", "unknown"]

OPINION_CACHE_TTL_SECONDS = 7 * 24 * 3600  # keyed by radar date, so long-lived is safe
_KHMER_RE = re.compile(r"[ក-៿]")
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$")

INSPECTOR_INSTRUCTION = """You are a flood-mapping analyst describing Sentinel-1 radar images of one
Cambodian commune. You are NOT told the official risk level and you never set or change the
official risk level; you only describe the new water you can see inside the commune boundary.

How to read the images: all images cover the same bounding box (north up) rendered from
Sentinel-1 C-band VV backscatter (-22 dB black to -4 dB white). If a yellow outline is shown,
it marks the exact commune boundary; judge ONLY the area INSIDE the yellow outline and ignore
changes outside it.
- Image 1 (dry-season baseline) and Image 2 (recent pass): open water and flooded fields are
  smooth and look dark or black; dry land, crops, trees and buildings look grey to bright.
  Rivers and permanent lakes are dark in both.
- Image 3 (when provided) is a standard multi-temporal RGB change composite of the exact same
  raw radar bands (Red = dry-season baseline, Green = recent pass, Blue = recent pass):
  * RED or bright magenta-red patches = land that was bright in baseline and turned dark/smooth
    in the recent pass (NEW standing water / floodwater).
  * BLACK = dark in both (permanent rivers, canals, reservoirs, ponds - NOT new floodwater).
  * GREY / WHITE = unchanged dry land or vegetation.
  * CYAN / BLUE-GREEN = brighter in the recent pass than baseline (crop growth or receding
    water - NOT new floodwater).

Task: describe coherent NEW standing water (dark in Image 2 vs bright in Image 1; distinct red
patches in Image 3) INSIDE the yellow commune outline. Ignore isolated 1-2 pixel radar speckle,
permanent black water bodies, and cyan areas.
- visual_flood_extent: "none" (no coherent new red/dark water patches inside the boundary,
  only speckle or unchanged ponds), "localized" (distinct new water patches covering roughly
  2-10% of the commune), "moderate" (substantial new water covering roughly 10-25% of the
  commune), "widespread" (large expanses covering >25% of the commune), or "inconclusive"
  (images blank, corrupted, cut off, or you are unsure).
- estimated_new_water_band: rough share of the area INSIDE the commune outline that is newly
  flooded: "0-2%" | "2-10%" | "10-25%" | ">25%" | "unknown".
- visual_change_quadrants: up to 3 of "north", "south", "east", "west", "northeast",
  "northwest", "southeast", "southwest", "center" where the new water inside the boundary lies.
Prefer "inconclusive" to guessing. Do not invent place names, readings, or dates.

Return ONLY one JSON object with exactly these keys:
{"visual_flood_extent": "none" | "localized" | "moderate" | "widespread" | "inconclusive",
 "estimated_new_water_band": "0-2%" | "2-10%" | "10-25%" | ">25%" | "unknown",
 "visual_change_quadrants": ["up to 3 directions"],
 "observed_change_summary_en": "at most 2 plain English sentences on what changed inside the boundary",
 "observed_change_summary_kh": "the same summary in plain Khmer script, no English words",
 "confidence": "low" | "medium" | "high",
 "caveats": ["up to 3 short English caveats"]}"""

_INCONCLUSIVE_EN = "No Gemini second opinion is available; rely on the official risk level."
_INCONCLUSIVE_KH = "មិនទាន់មានមតិទីពីរពី Gemini ទេ។ សូមប្រើកម្រិតហានិភ័យផ្លូវការ។"
SEASONAL_RECESSION_MONTHS = (11, 12, 1)
SEASONAL_RECESSION_NOTE = (
    "Post-monsoon recession window (Nov-Jan) with non-rising gauge; withheld from mismatch."
)
_LOW_TIERS = (RiskTier.NORMAL, RiskTier.ADVISORY)
_HIGH_TIERS = (RiskTier.WARNING, RiskTier.DANGER)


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
    # Blind two-stage mode: the model never saw the tier; agreement is reconciled in code.
    blind_mode: bool = True
    seasonal_recession: bool = False
    visual_flood_extent: str | None = None
    estimated_new_water_band: str | None = None
    visual_change_quadrants: list[str] = Field(default_factory=list)


class _BlindModelVerdict(BaseModel):
    """The exact JSON contract Gemini must return (no tier, no agreement)."""

    model_config = ConfigDict(extra="ignore")

    visual_flood_extent: FloodExtent
    estimated_new_water_band: NewWaterBand
    visual_change_quadrants: list[str] = Field(default_factory=list, max_length=3)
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


def reconcile_blind_verdict(
    extent: str,
    official_tier: RiskTier,
    *,
    scene_month: int | None = None,
    station_rate: float | None = None,
) -> tuple[Agreement, bool, str | None]:
    """Deterministic (agreement, seasonal_recession, note) from a blind extent and a tier."""
    if extent == "inconclusive":
        return "inconclusive", False, None
    much_water = extent in ("moderate", "widespread")
    if (
        much_water
        and official_tier in _LOW_TIERS
        and scene_month in SEASONAL_RECESSION_MONTHS
        and (station_rate is None or station_rate <= 0.0)
    ):
        return "inconclusive", True, SEASONAL_RECESSION_NOTE
    if much_water and official_tier in _LOW_TIERS:
        return "more_water_than_predicted", False, None
    if extent == "none" and official_tier in _HIGH_TIERS:
        return "less_water_than_predicted", False, None
    return "consistent", False, None


def _fmt(value: float | None, unit: str) -> str:
    return f"{value}{unit}" if value is not None else "unknown"


def _prompt(
    commune_code: str,
    name_en: str,
    province: str | None,
    stats: SatelliteStats,
    thumbs: FloodThumbnails,
) -> str:
    """Blind context only: no tier, reason, lead time, or Earth Engine flood numbers."""
    return (
        f"Commune: {name_en} ({commune_code}){', ' + province if province else ''}, Cambodia.\n"
        f"Commune area: {_fmt(stats.total_area_km2, ' km²')}.\n"
        f"Image 1 is the baseline ({thumbs.baseline_label}). "
        f"Image 2 is the recent pass ({thumbs.recent_date or stats.sar_scene_date})."
    )


def _scene_month(scene_date: str | None) -> int | None:
    try:
        return date.fromisoformat(str(scene_date)[:10]).month
    except (TypeError, ValueError):
        return None


def _response_text(response) -> str:
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return ""
    parts = getattr(getattr(candidates[0], "content", None), "parts", None) or []
    return "".join(part.text for part in parts if getattr(part, "text", None)).strip()


def _parse_verdict(text: str) -> _BlindModelVerdict:
    """Strict JSON -> verdict; raises ValueError/ValidationError on any deviation."""
    payload = json.loads(_FENCE_RE.sub("", text.strip()))
    if not isinstance(payload, dict):
        raise ValueError("model returned a non-object JSON value")
    return _BlindModelVerdict.model_validate(payload)


class SatelliteInspector:
    """Blind Gemini radar description, reconciled in code with a commune's official tier."""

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

    async def inspect(
        self,
        commune_code: str,
        *,
        scene_date: date | None = None,
        replay_tier: RiskTier | None = None,
    ) -> SatelliteOpinion:
        """Second opinion for one commune. Raises only CommuneNotFound.

        `scene_date` replays the Sentinel-1 window ending that day; `replay_tier`
        reconciles against that tier instead of the stored official one.
        """
        gazetteer = self._pipeline.gazetteer
        as_of = (
            datetime(scene_date.year, scene_date.month, scene_date.day, tzinfo=timezone.utc)
            if scene_date is not None
            else None
        )
        state = await self._earth_engine.get_commune_satellite(
            gazetteer, commune_code, as_of=as_of
        )
        stats = state.stats
        risk: CommuneRisk | None = None
        official_tier: RiskTier | None = replay_tier
        try:
            risk = await self._pipeline.repo.get_commune_risk(commune_code)
            if official_tier is None and risk is not None:
                official_tier = risk.tier
            if state.gee_status != "ready" or stats is None or not stats.sar_scene_date:
                return self._inconclusive(
                    commune_code,
                    official_tier,
                    stats,
                    "No recent Sentinel-1 radar pass is available.",
                )
            if official_tier is None:
                return self._inconclusive(
                    commune_code, None, stats, "No official risk assessment is stored yet."
                )

            store = self._pipeline.state_store
            cache_key = f"gemini_sat_blind:v3:{commune_code}:{stats.sar_scene_date}"
            blind = await store.get_json(cache_key) if store is not None else None
            cached = isinstance(blind, dict)
            if cached:
                try:
                    verdict = _BlindModelVerdict.model_validate(blind["verdict"])
                except (KeyError, TypeError, ValidationError):
                    cached = False
            if not cached:
                settings = self._pipeline.settings
                if not settings.has_gemini:
                    return self._inconclusive(
                        commune_code, official_tier, stats, "Gemini is not configured on this server."
                    )
                thumbs = await self._earth_engine.get_flood_thumbnails(
                    gazetteer, commune_code, as_of=as_of
                )
                if thumbs is None:
                    return self._inconclusive(
                        commune_code,
                        official_tier,
                        stats,
                        "Earth Engine radar thumbnails are unavailable.",
                    )
                commune = gazetteer.get(commune_code)
                prompt = _prompt(
                    commune_code,
                    state.name_en,
                    getattr(commune, "province_en", None),
                    stats,
                    thumbs,
                )
                verdict, model = await self._ask_gemini(prompt, thumbs)
                blind = {
                    "verdict": verdict.model_dump(mode="json"),
                    "model": model,
                    "baseline_label": thumbs.baseline_label,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                }
                if store is not None:
                    await store.set_json(cache_key, blind, ttl_seconds=OPINION_CACHE_TTL_SECONDS)

            station_rate = (
                None if replay_tier is not None else await self._station_rate(risk)
            )
            agreement, seasonal, note = reconcile_blind_verdict(
                verdict.visual_flood_extent,
                official_tier,
                scene_month=_scene_month(stats.sar_scene_date),
                station_rate=station_rate,
            )
            caveats = [c.strip() for c in verdict.caveats if c and c.strip()]
            if note:
                caveats.insert(0, note)
            opinion = SatelliteOpinion(
                commune_code=commune_code,
                agreement=agreement,
                observed_change_summary_en=verdict.observed_change_summary_en.strip(),
                observed_change_summary_kh=verdict.observed_change_summary_kh.strip(),
                confidence=verdict.confidence,
                caveats=caveats[:5],
                official_risk_tier=official_tier,
                sar_scene_date=stats.sar_scene_date,
                baseline_label=blind.get("baseline_label"),
                model=blind.get("model"),
                cached=cached,
                generated_at=blind.get("generated_at") or datetime.now(timezone.utc),
                seasonal_recession=seasonal,
                visual_flood_extent=verdict.visual_flood_extent,
                estimated_new_water_band=verdict.estimated_new_water_band,
                visual_change_quadrants=list(verdict.visual_change_quadrants),
            )
            if not cached:
                log_event(
                    log,
                    "SATELLITE_OPINION_COMPUTED",
                    commune=commune_code,
                    agreement=opinion.agreement,
                    extent=verdict.visual_flood_extent,
                    confidence=opinion.confidence,
                    tier=official_tier.value,
                    replay=scene_date is not None or replay_tier is not None,
                    sar_date=stats.sar_scene_date,
                    model=opinion.model,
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
                official_tier,
                stats,
                f"Gemini second opinion failed ({type(exc).__name__}).",
            )

    async def _station_rate(self, risk: CommuneRisk | None) -> float | None:
        """Latest gauge rate of rise for the commune's station; None when unknown."""
        if risk is None or not risk.station_id:
            return None
        try:
            snapshot = await self._pipeline.repo.latest_observation(risk.station_id)
        except Exception:  # noqa: BLE001 - unknown rate is handled conservatively
            return None
        return snapshot.rate_of_rise_m_per_hr if snapshot is not None else None

    async def _ask_gemini(
        self, prompt: str, thumbs: FloodThumbnails
    ) -> tuple[_BlindModelVerdict, str]:
        settings = self._pipeline.settings
        if self._client is None:
            self._client = create_genai_client(settings)
        rotator = rotator_for(settings.gemini_model_chain, state_store=self._pipeline.state_store)
        parts: list[dict] = [
            {"text": "Image 1: dry-season baseline (yellow outline = commune boundary)."},
            {"inline_data": {"mime_type": "image/png", "data": thumbs.baseline_png}},
            {"text": "Image 2: recent radar pass (yellow outline = commune boundary)."},
            {"inline_data": {"mime_type": "image/png", "data": thumbs.recent_png}},
        ]
        if thumbs.change_composite_png:
            parts.extend(
                [
                    {
                        "text": (
                            "Image 3: multi-temporal SAR RGB change composite "
                            "(R=dry baseline, G=recent, B=recent; red = newly dark water, "
                            "black = permanent water, cyan = brighter/receding, "
                            "yellow outline = commune boundary)."
                        )
                    },
                    {
                        "inline_data": {
                            "mime_type": "image/png",
                            "data": thumbs.change_composite_png,
                        }
                    },
                ]
            )
        parts.append({"text": prompt})
        contents = [{"role": "user", "parts": parts}]
        config = {
            "temperature": 0.0,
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
        official_tier: RiskTier | None,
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
            official_risk_tier=official_tier,
            sar_scene_date=stats.sar_scene_date if stats is not None else None,
            generated_at=datetime.now(timezone.utc),
        )
