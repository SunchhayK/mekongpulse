"""Advisor tool registry (FR-08, Slice 5.1).

Plain async methods carrying tool descriptions, consumed both by the
google-genai function-calling loop and by Google ADK when available. Every
tool returns a JSON-serializable dict and degrades with {"error": ...} instead
of raising, so the LLM can recover conversationally.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from .agronomy import primary_directive
from .bulletin import (
    BRAND_WRITTEN,
    commune_deeplink,
    format_bilingual_broadcast,
    format_cambodia_time,
)
from .earth_engine import EarthEngineService
from .models import Commune, CommuneRisk, CropStage, CropType, RiskTier
from .mrc import MRCTelemetryError
from .pipeline import AssessmentUnavailable, CommuneNotFound, Pipeline
from .satellite_inspector import SatelliteInspector
from .scenario import (
    _resolve_province_deltas,
    _resolve_station_deltas,
    build_harvest_triage,
    simulate_basin_scenario,
    validate_scenario_deltas,
)
from .spatial import OutsideBasinError
from .stations import load_stations

log = logging.getLogger("mekongpulse.advisor")

TELEGRAM_MESSAGE_LIMIT = 4096

ChannelPublisher = Callable[[str], Awaitable[dict]]


class AdvisorToolContext:
    """Holds the per-request dependencies injected into every tool call.

    `authorized` gates the publish action (the officer token); `publisher` is
    the async callable that posts to the public Telegram channel;
    `satellite_inspector` is built lazily from the pipeline when not injected.
    All are optional so existing constructions with just a pipeline keep working.
    """

    def __init__(
        self,
        pipeline: Pipeline,
        *,
        authorized: bool = False,
        publisher: ChannelPublisher | None = None,
        satellite_inspector: SatelliteInspector | None = None,
    ) -> None:
        self.pipeline = pipeline
        self.repo = pipeline.repo
        self.authorized = authorized
        self.publisher = publisher
        self._satellite_inspector = satellite_inspector

    @property
    def gazetteer(self):
        return self.pipeline.gazetteer

    @property
    def satellite_inspector(self) -> SatelliteInspector:
        if self._satellite_inspector is None:
            earth_engine = EarthEngineService(
                settings=self.pipeline.settings, state_store=self.pipeline.state_store
            )
            self._satellite_inspector = SatelliteInspector(self.pipeline, earth_engine)
        return self._satellite_inspector


TOOL_DESCRIPTIONS: dict[str, str] = {
    "get_station_telemetry": (
        "Get the latest water level, alarm/flood stages, and rate of rise for an MRC "
        "river station. Station ids: 014501 Stung Treng (Mekong), 014901 Kratie (Mekong), "
        "019802 Kompong Cham (Mekong), 019806 Neak Luong (Mekong), "
        "020102 Prek Kdam (Tonle Sap), 020106 Kampong Luong (Tonle Sap), "
        "033401 Chaktomuk (Bassac), 033402 Koh Khel (Bassac), "
        "430102 Siempang (Sekong), 550106 Kamrieng (Stung Kamrieng), "
        "550107 Phnom Koy (Stung Koy)."
    ),
    "resolve_commune_by_location": (
        "Resolve a GPS latitude/longitude to the Cambodian commune (MEF gazetteer) that "
        "contains it. Returns the commune code, names, district, province, and the "
        "resolution method."
    ),
    "search_commune": (
        "Search Cambodian communes by name (Khmer or English), district, or province. "
        "Returns the best matches with commune codes."
    ),
    "evaluate_crop_directive": (
        "Evaluate the flood risk and agronomic directives for a commune given the crop "
        "type (RICE, VEGETABLES, LIVESTOCK; default RICE) and rice crop stage "
        "(TILLERING, VEGETATIVE, FLOWERING, RIPENING). Returns the risk tier, "
        "estimated time until water arrival in hours, and ordered field actions."
    ),
    "synthesize_voice_bulletin": (
        "Generate the spoken Khmer voice bulletin (MP3) for a commune. Returns the audio "
        "URL when synthesis is available, else the Khmer bulletin text."
    ),
    "get_commune_evidence": (
        "Get the compact evidence pack behind a commune's risk row: data confidence, "
        "telemetry freshness, QC summary, and the evidence chain. Call it before "
        "reporting a tier to an official; treat missing evidence as unknown."
    ),
    "get_commune_risk": (
        "Get the latest stored flood risk row for a commune, including current risk tier, "
        "7-day forecast tier and lead days, and confidence score."
    ),
    "draft_status_update": (
        "Draft a deterministic bilingual (Khmer/English) official status update for the "
        "given commune codes from stored risk rows only. No invented readings. Draft "
        "first; publish only when the officer explicitly asks."
    ),
    "publish_to_channel": (
        "ACTION: post the deterministic draft_status_update text for the given commune "
        "codes to the public Telegram channel. You cannot supply message text: the "
        "system builds it from stored risk rows. Requires officer authorization; publish "
        "only after drafting and only when the officer explicitly asks."
    ),
    "inspect_satellite": (
        "Gemini second opinion on Sentinel-1 radar imagery for a commune: compares the "
        "dry-season baseline with the latest radar pass and the official risk tier, and "
        "returns agreement (consistent, more_water_than_predicted, "
        "less_water_than_predicted, inconclusive), a Khmer and English summary of the "
        "observed change, confidence, and caveats. Use it when asked whether the "
        "satellite or radar agrees with the forecast. It never changes the official tier."
    ),
    "simulate_basin_scenario": (
        "What-if simulation: re-run the live rule engine (SpatialRiskClassifier) over every "
        "commune with overridden gauge water levels (metres, keyed by station id or name) "
        "and/or extra province rainfall (mm, keyed by province name). Returns baseline vs "
        "scenario tier counts, the top escalated communes with drivers and provenance tags, "
        "and the scenario harvest triage. It is a rule-engine re-run, not a hydrodynamic "
        "model; cite its provenance tags."
    ),
    "get_harvest_triage": (
        "Rank communes at or above a risk tier by severity, then lead time, then score, with "
        "the primary harvest/field action for the given crop stage and provenance tags. "
        "Use it for 'which communes should harvest first' questions."
    ),
}

_DELTA_ITEMS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "delta": {"type": "number"},
        },
        "required": ["name", "delta"],
    },
}

FUNCTION_DECLARATIONS: list[dict] = [
    {
        "name": "get_station_telemetry",
        "description": TOOL_DESCRIPTIONS["get_station_telemetry"],
        "parameters": {
            "type": "object",
            "properties": {
                "station_id": {
                    "type": "string",
                    "description": "MRC station id, e.g. 033401",
                }
            },
            "required": ["station_id"],
        },
    },
    {
        "name": "resolve_commune_by_location",
        "description": TOOL_DESCRIPTIONS["resolve_commune_by_location"],
        "parameters": {
            "type": "object",
            "properties": {
                "latitude": {"type": "number", "description": "GPS latitude in WGS84"},
                "longitude": {"type": "number", "description": "GPS longitude in WGS84"},
            },
            "required": ["latitude", "longitude"],
        },
    },
    {
        "name": "search_commune",
        "description": TOOL_DESCRIPTIONS["search_commune"],
        "parameters": {
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Commune/district name"}},
            "required": ["name"],
        },
    },
    {
        "name": "evaluate_crop_directive",
        "description": TOOL_DESCRIPTIONS["evaluate_crop_directive"],
        "parameters": {
            "type": "object",
            "properties": {
                "commune_id": {"type": "string", "description": "MEF commune code, e.g. 080404"},
                "crop_stage": {
                    "type": "string",
                    "enum": [s.value for s in CropStage],
                    "description": "Rice growth stage",
                },
                "crop_type": {
                    "type": "string",
                    "enum": [t.value for t in CropType],
                    "description": "Crop profile (RICE, VEGETABLES, LIVESTOCK); defaults to RICE",
                },
            },
            "required": ["commune_id", "crop_stage"],
        },
    },
    {
        "name": "synthesize_voice_bulletin",
        "description": TOOL_DESCRIPTIONS["synthesize_voice_bulletin"],
        "parameters": {
            "type": "object",
            "properties": {
                "commune_id": {"type": "string", "description": "MEF commune code"}
            },
            "required": ["commune_id"],
        },
    },
    {
        "name": "get_commune_evidence",
        "description": TOOL_DESCRIPTIONS["get_commune_evidence"],
        "parameters": {
            "type": "object",
            "properties": {
                "commune_id": {"type": "string", "description": "MEF commune code, e.g. 080404"}
            },
            "required": ["commune_id"],
        },
    },
    {
        "name": "get_commune_risk",
        "description": TOOL_DESCRIPTIONS["get_commune_risk"],
        "parameters": {
            "type": "object",
            "properties": {
                "commune_id": {"type": "string", "description": "MEF commune code, e.g. 080404"}
            },
            "required": ["commune_id"],
        },
    },
    {
        "name": "draft_status_update",
        "description": TOOL_DESCRIPTIONS["draft_status_update"],
        "parameters": {
            "type": "object",
            "properties": {
                "commune_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "MEF commune codes to include, e.g. [\"080404\"]",
                },
                "locale": {
                    "type": "string",
                    "enum": ["km", "en"],
                    "description": "Primary audience language (both texts are returned)",
                },
            },
            "required": ["commune_ids"],
        },
    },
    {
        "name": "publish_to_channel",
        "description": TOOL_DESCRIPTIONS["publish_to_channel"],
        "parameters": {
            "type": "object",
            "properties": {
                "commune_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "MEF commune codes whose drafted status update to post",
                },
            },
            "required": ["commune_ids"],
        },
    },
    {
        "name": "inspect_satellite",
        "description": TOOL_DESCRIPTIONS["inspect_satellite"],
        "parameters": {
            "type": "object",
            "properties": {
                "commune_code": {"type": "string", "description": "MEF commune code, e.g. 080404"}
            },
            "required": ["commune_code"],
        },
    },
    {
        "name": "simulate_basin_scenario",
        "description": TOOL_DESCRIPTIONS["simulate_basin_scenario"],
        "parameters": {
            "type": "object",
            "properties": {
                "station_deltas_m": {
                    **_DELTA_ITEMS,
                    "description": (
                        "Gauge overrides: name = station id or name (e.g. Kratie), "
                        "delta = metres added to the current level"
                    ),
                },
                "province_rain_deltas_mm": {
                    **_DELTA_ITEMS,
                    "description": (
                        "Rain overrides: name = province (e.g. Kandal), "
                        "delta = extra rainfall in mm"
                    ),
                },
                "crop_stage": {
                    "type": "string",
                    "enum": [s.value for s in CropStage],
                    "description": "Crop stage for the triage actions (default RIPENING)",
                },
            },
        },
    },
    {
        "name": "get_harvest_triage",
        "description": TOOL_DESCRIPTIONS["get_harvest_triage"],
        "parameters": {
            "type": "object",
            "properties": {
                "crop_stage": {
                    "type": "string",
                    "enum": [s.value for s in CropStage],
                    "description": "Crop stage (default RIPENING)",
                },
                "min_tier": {
                    "type": "string",
                    "enum": [t.value for t in RiskTier],
                    "description": "Lowest tier to include (default ADVISORY)",
                },
                "limit": {"type": "integer", "description": "Max rows (1-50, default 10)"},
            },
        },
    },
]

_TOOL_TOP_N = 10


def _as_delta_map(value) -> dict[str, float]:
    """Accept {name: delta} (ADK) or [{name, delta}] (function declarations)."""
    if not value:
        return {}
    if isinstance(value, dict):
        return {str(k): float(v) for k, v in value.items()}
    return {str(item["name"]): float(item["delta"]) for item in value}


_TIER_EN_TITLE = {
    RiskTier.NORMAL: "Normal",
    RiskTier.ADVISORY: "Advisory",
    RiskTier.WARNING: "Warning",
    RiskTier.DANGER: "Danger",
}

_SOURCE_KH = {
    "live": "ផ្ទាល់",
    "fallback": "ប៉ាន់ស្មានជំនួស",
    "cache": "ទិន្នន័យរក្សាទុក",
}


def _status_line_kh(
    risk: CommuneRisk,
    commune: Commune | None,
    web_base_url: str | None,
) -> str:
    province_kh = f"ខេត្ត{commune.province_kh}" if commune and commune.province_kh else ""
    loc = f" ({province_kh})" if province_kh else ""
    lead = (
        f" · ទឹកអាចមកដល់ក្នុងប្រហែល {risk.lead_time_hours} ម៉ោងទៀត"
        if risk.lead_time_hours is not None
        else ""
    )
    url = commune_deeplink(web_base_url, risk.commune_code, locale="km")
    return (
        f"• [ឃុំ{risk.commune_name_kh}]({url}){loc}៖ "
        f"{risk.tier.emoji} **{risk.tier.label_kh}**{lead}"
    )


def _status_line_en(
    risk: CommuneRisk,
    commune: Commune | None,
    web_base_url: str | None,
) -> str:
    province_en = (
        f"{commune.province_en} Province"
        if commune and commune.province_en
        else (f"{risk.province} Province" if risk.province else "")
    )
    loc = f" ({province_en})" if province_en else ""
    lead = (
        f" · water may arrive in ~{risk.lead_time_hours}h"
        if risk.lead_time_hours is not None
        else ""
    )
    url = commune_deeplink(web_base_url, risk.commune_code, locale="en")
    return (
        f"• [{risk.commune_name_en} Commune]({url}){loc}: "
        f"{risk.tier.emoji} **{_TIER_EN_TITLE[risk.tier]}**{lead}"
    )


class AdvisorTools:
    def __init__(self, context: AdvisorToolContext) -> None:
        self._ctx = context
        # Structured payload of the last successful what-if run (for UI cards).
        self.last_scenario: dict | None = None

    def _station_name_kh(self, station_id: str | None) -> str | None:
        if not station_id:
            return None
        stations = load_stations(str(self._ctx.pipeline.settings.data_dir))
        cfg = stations.get(station_id)
        return cfg.name_kh if cfg is not None else None

    async def get_station_telemetry(self, station_id: str) -> dict:
        """Latest water level and stages for an MRC station (grounded, INV-01)."""
        stations = load_stations(str(self._ctx.pipeline.settings.data_dir))
        cfg = stations.get(station_id)
        if cfg is None:
            return {
                "error": f"unknown station {station_id}",
                "known_stations": sorted(stations.keys()),
            }
        snapshot = await self._ctx.repo.latest_observation(station_id)
        if snapshot is None:
            try:
                snapshot = await self._ctx.pipeline.mrc.fetch_station(
                    station_id,
                    fallback_alarm_stage_m=cfg.alarm_stage_m,
                    fallback_flood_stage_m=cfg.flood_stage_m,
                )
                await self._ctx.repo.save_observation(snapshot)
            except MRCTelemetryError as exc:
                return {"error": f"telemetry unavailable: {exc}"}
        return {
            "station_id": snapshot.station_id,
            "name": snapshot.name,
            "station_name_kh": cfg.name_kh,
            "river": snapshot.river,
            "water_level_m": snapshot.level_m,
            "alarm_stage_m": snapshot.alarm_stage_m,
            "flood_stage_m": snapshot.flood_stage_m,
            "rate_of_rise_m_per_hr": snapshot.rate_of_rise_m_per_hr,
            "recorded_at": snapshot.recorded_at.isoformat(),
            "estimated": snapshot.is_stale_fallback or snapshot.source == "cache",
            "source": snapshot.source,
            "source_kh": _SOURCE_KH.get(snapshot.source),
            "staleness_minutes": snapshot.staleness_minutes,
        }

    async def resolve_commune_by_location(self, latitude: float, longitude: float) -> dict:
        """Resolve GPS coordinates to a commune via the STRtree gazetteer."""
        try:
            resolved = self._ctx.gazetteer.resolve(float(latitude), float(longitude))
        except OutsideBasinError:
            return {
                "error": "location is outside Cambodia; ask the user for their commune name "
                "and use search_commune instead"
            }
        c = resolved.commune
        return {
            "commune_code": c.code,
            "commune_name_kh": c.name_kh,
            "commune_name_en": c.name_en,
            "district_en": c.district_en,
            "province_en": c.province_en,
            "nearest_station_id": c.nearest_station_id,
            "method": resolved.method,
            "distance_km": resolved.distance_km,
        }

    async def search_commune(self, name: str) -> dict:
        """Search communes by Khmer/English name, district, or province."""
        hits = self._ctx.gazetteer.search(str(name), limit=5)
        return {
            "results": [
                {
                    "commune_code": c.code,
                    "commune_name_kh": c.name_kh,
                    "commune_name_en": c.name_en,
                    "district_en": c.district_en,
                    "province_en": c.province_en,
                }
                for c in hits
            ]
        }

    async def evaluate_crop_directive(
        self, commune_id: str, crop_stage: str | None = None, crop_type: str = "RICE"
    ) -> dict:
        """Risk tier + ordered agronomic directives for a commune, crop type, and crop stage.

        No stage means stage unknown: stage-agnostic directives, never a RIPENING default.
        """
        try:
            stage = CropStage(str(crop_stage).strip().upper()) if crop_stage else None
        except ValueError:
            return {
                "error": f"invalid crop_stage {crop_stage!r}",
                "valid_stages": [s.value for s in CropStage],
            }
        try:
            ctype = CropType(str(crop_type).strip().upper()) if crop_type else CropType.RICE
        except ValueError:
            return {
                "error": f"invalid crop_type {crop_type!r}",
                "valid_crop_types": [t.value for t in CropType],
            }
        try:
            assessment = await self._ctx.pipeline.assess_commune(
                commune_id, stage, crop_type=ctype, polish_mode="cache_only"
            )
        except (CommuneNotFound, AssessmentUnavailable) as exc:
            return {"error": str(exc)}
        primary = primary_directive(assessment.directives)
        commune = self._ctx.gazetteer.get(assessment.commune_code)
        station_name_kh = (
            self._station_name_kh(commune.nearest_station_id) if commune is not None else None
        )
        return {
            "commune_code": assessment.commune_code,
            "commune_name_kh": assessment.commune_name_kh,
            "commune_name_en": assessment.commune_name_en,
            "station_name_kh": station_name_kh,
            "crop_type": ctype.value,
            "crop_type_kh": ctype.label_kh,
            "risk_tier": assessment.risk_tier.value,
            "risk_tier_kh": assessment.risk_tier.label_kh,
            "risk_score": assessment.score,
            "estimated": assessment.estimated,
            "lead_time_hours": assessment.lead_time_hours,
            "confidence_score": assessment.confidence_score,
            "confidence_level": assessment.confidence_level,
            "forecast_tier": assessment.forecast_tier.value if assessment.forecast_tier else None,
            "forecast_tier_kh": (
                assessment.forecast_tier.label_kh if assessment.forecast_tier else None
            ),
            "forecast_lead_days": assessment.forecast_lead_days,
            "forecast_horizon_days": assessment.forecast_horizon_days,
            "primary_directive": primary.action_code,
            "directives": [
                {
                    "action_code": d.action_code,
                    "title_en": d.title_en,
                    "title_kh": d.title_kh,
                    "urgency": d.urgency.value,
                }
                for d in assessment.directives
            ],
            "khmer_bulletin": assessment.khmer_bulletin,
            "english_bulletin": assessment.english_bulletin,
        }

    async def get_commune_risk(self, commune_id: str) -> dict:
        """Latest stored risk assessment for a commune, including forecast & confidence."""
        risk = await self._ctx.repo.get_commune_risk(commune_id)
        if risk is None:
            return {"error": f"no stored risk data for commune {commune_id}"}
        return {
            "commune_code": risk.commune_code,
            "commune_name_kh": risk.commune_name_kh,
            "commune_name_en": risk.commune_name_en,
            "province": risk.province,
            "tier": risk.tier.value,
            "tier_kh": risk.tier.label_kh,
            "score": risk.score,
            "reason": risk.reason.value,
            "lead_time_hours": risk.lead_time_hours,
            "station_id": risk.station_id,
            "station_name_kh": self._station_name_kh(risk.station_id),
            "station_level_m": risk.station_level_m,
            "estimated": risk.estimated,
            "confidence_score": risk.confidence_score,
            "confidence_level": risk.confidence_level,
            "forecast_tier": risk.forecast_tier.value if risk.forecast_tier else None,
            "forecast_tier_kh": risk.forecast_tier.label_kh if risk.forecast_tier else None,
            "forecast_lead_days": risk.forecast_lead_days,
            "forecast_horizon_days": risk.forecast_horizon_days,
            "forecast_sources": list(risk.forecast_sources),
            "updated_at": risk.updated_at.isoformat(),
        }

    async def synthesize_voice_bulletin(self, commune_id: str) -> dict:
        """Spoken Khmer MP3 bulletin for a commune; text when TTS is unavailable."""
        try:
            assessment = await self._ctx.pipeline.assess_commune(
                commune_id, None, with_audio=True, polish_mode="cache_only"
            )
        except (CommuneNotFound, AssessmentUnavailable) as exc:
            return {"error": str(exc)}
        if assessment.audio is not None:
            return {
                "audio_url": assessment.audio.url,
                "duration_seconds": assessment.audio.duration_seconds,
                "risk_tier": assessment.risk_tier.value,
                "risk_tier_kh": assessment.risk_tier.label_kh,
            }
        return {
            "audio_url": None,
            "reason": "voice synthesis unavailable; reply with the Khmer text bulletin",
            "risk_tier": assessment.risk_tier.value,
            "risk_tier_kh": assessment.risk_tier.label_kh,
            "khmer_bulletin": assessment.khmer_bulletin,
        }

    async def get_commune_evidence(self, commune_id: str) -> dict:
        """Compact evidence pack for a commune (confidence, freshness, QC, chain).

        `mekong_shared.evidence` is optional at runtime (added by a separate
        workstream): the import is lazy and a missing module degrades to an
        {"error": ...} payload the LLM can recover from.
        """
        try:
            from mekong_shared.evidence import build_evidence
        except Exception as exc:  # noqa: BLE001 - evidence module is optional
            return {"error": f"evidence module unavailable: {exc}"}
        try:
            payload = build_evidence(self._ctx.pipeline, commune_id)
            if inspect.isawaitable(payload):
                payload = await payload
        except Exception as exc:  # noqa: BLE001 - tool contract: never raise
            return {"error": f"evidence unavailable: {exc}"}
        if hasattr(payload, "model_dump"):
            payload = payload.model_dump(mode="json")
        if not isinstance(payload, dict):
            return {"error": "evidence module returned an unsupported payload type"}
        stored_risk = await self._ctx.repo.get_commune_risk(commune_id)
        payload.setdefault(
            "confidence_score",
            stored_risk.confidence_score if stored_risk is not None else None,
        )
        payload.setdefault(
            "confidence_level",
            payload.get("confidence")
            or (stored_risk.confidence_level if stored_risk is not None else None),
        )
        payload.setdefault(
            "forecast_tier",
            stored_risk.forecast_tier.value
            if stored_risk is not None and stored_risk.forecast_tier is not None
            else None,
        )
        payload.setdefault(
            "forecast_lead_days",
            stored_risk.forecast_lead_days if stored_risk is not None else None,
        )
        payload.setdefault(
            "forecast_horizon_days",
            stored_risk.forecast_horizon_days if stored_risk is not None else 7,
        )
        valid_tiers = {t.value for t in RiskTier}
        risk_tier_raw = payload.get("risk_tier") or (
            stored_risk.tier.value if stored_risk is not None else None
        )
        payload.setdefault(
            "tier_kh",
            RiskTier(risk_tier_raw).label_kh if risk_tier_raw in valid_tiers else None,
        )
        forecast_tier_raw = payload.get("forecast_tier")
        payload.setdefault(
            "forecast_tier_kh",
            RiskTier(forecast_tier_raw).label_kh if forecast_tier_raw in valid_tiers else None,
        )
        station_block = payload.get("station")
        station_id = (
            station_block.get("station_id") if isinstance(station_block, dict) else None
        ) or (stored_risk.station_id if stored_risk is not None else None)
        if station_id is None:
            commune = self._ctx.gazetteer.get(commune_id)
            station_id = commune.nearest_station_id if commune is not None else None
        payload.setdefault("station_name_kh", self._station_name_kh(station_id))
        return payload

    async def inspect_satellite(self, commune_code: str) -> dict:
        """Gemini radar second opinion for a commune; never changes the official tier."""
        try:
            opinion = await self._ctx.satellite_inspector.inspect(str(commune_code))
        except CommuneNotFound as exc:
            return {"error": str(exc)}
        return {
            **opinion.model_dump(mode="json"),
            "note": (
                "Advisory second opinion only; it never changes the official risk tier. "
                "Report the official tier from get_commune_risk."
            ),
        }

    async def draft_status_update(self, commune_ids: list[str], locale: str = "km") -> dict:
        """Deterministic bilingual official status text from stored risk rows.

        Same data source as the risk-map endpoint (`repo.risk_map()`); templates
        only, no LLM and no invented readings. Single-commune drafts render the
        full action-first structured bulletin with a direct commune deeplink.
        Unknown commune codes produce an explicit warning bullet in both languages.
        """
        risks = {risk.commune_code: risk for risk in await self._ctx.repo.risk_map()}
        web_base_url = self._ctx.pipeline.settings.web_base_url
        requested: list[str] = []
        seen: set[str] = set()
        for raw_code in commune_ids or []:
            code = str(raw_code)
            if code not in seen:
                seen.add(code)
                requested.append(code)

        # Single valid commune: render full structured farmer+officer bulletin.
        if len(requested) == 1:
            code = requested[0]
            risk = risks.get(code)
            commune = self._ctx.gazetteer.get(code)
            if risk is not None and commune is not None:
                station = (
                    await self._ctx.repo.latest_observation(risk.station_id)
                    if risk.station_id
                    else None
                )
                weather_by_province = await self._ctx.repo.latest_weather_by_province()
                weather = weather_by_province.get(commune.province_code or "")
                directives = self._ctx.pipeline.agri.evaluate(
                    risk.tier,
                    None,  # a draft reaches every stage: stage-unknown advice
                    rain_48h_mm=weather.precipitation_48h_mm if weather else 0.0,
                    soil_moisture_pct=weather.soil_moisture_pct if weather else None,
                    lead_time_hours=risk.lead_time_hours,
                    rain_7d_mm=weather.precipitation_7d_mm if weather else None,
                    forecast_tier=risk.forecast_tier,
                    forecast_lead_days=risk.forecast_lead_days,
                )
                kh_text, en_text = self._ctx.pipeline.bulletin.build_templates(  # type: ignore[union-attr]
                    commune,
                    risk,
                    directives,
                    station,
                    weather,
                    web_base_url=web_base_url,
                )
                return {"khmer": kh_text, "english": en_text}

        time_kh, time_en = format_cambodia_time()
        khmer = ["📣 **បច្ចុប្បន្នភាពស្ថានភាពទឹក និងហានិភ័យ**"]
        english = ["📣 **Water & Flood Status Update**"]
        if not requested:
            khmer.append("• ⚠️ គ្មានឃុំត្រូវបានជ្រើសរើសទេ")
            english.append("• ⚠️ No commune codes provided")
        for commune_id in requested:
            risk = risks.get(commune_id)
            if risk is None:
                khmer.append(f"• ⚠️ មិនមានទិន្នន័យហានិភ័យសម្រាប់ឃុំ {commune_id}")
                english.append(f"• ⚠️ No stored risk data for commune {commune_id}")
                continue
            commune = self._ctx.gazetteer.get(commune_id)
            khmer.append(_status_line_kh(risk, commune, web_base_url))
            english.append(_status_line_en(risk, commune, web_base_url))
        khmer.append("")
        khmer.append(f"_{BRAND_WRITTEN} · {time_kh}_")
        english.append("")
        english.append(f"_{BRAND_WRITTEN} · {time_en}_")
        return {"khmer": "\n".join(khmer), "english": "\n".join(english)}

    async def publish_to_channel(self, commune_ids: list[str]) -> dict:
        """ACTION: post the deterministic status update for `commune_ids` to the channel.

        The text is always `draft_status_update`'s template output, so
        model-authored prose can never reach the public channel. Every
        requested commune must have a stored risk row. Result statuses: denied
        (no officer authorization), unavailable (no publisher wired), posted,
        or error with a detail.
        """
        if not self._ctx.authorized:
            return {
                "status": "denied",
                "detail": "Officer authorization required",
                "detail_kh": "ទាមទារការអនុញ្ញាតពីមន្ត្រីមានសមត្ថកិច្ច",
            }
        if self._ctx.publisher is None:
            return {"status": "unavailable"}
        requested = list(dict.fromkeys(str(code) for code in commune_ids or []))
        if not requested:
            return {"status": "error", "detail": "no commune codes provided"}
        stored = {risk.commune_code for risk in await self._ctx.repo.risk_map()}
        missing = [code for code in requested if code not in stored]
        if missing:
            return {
                "status": "error",
                "detail": f"no stored risk data for commune(s) {', '.join(missing)}",
            }
        draft = await self.draft_status_update(requested)
        text = format_bilingual_broadcast(
            draft["khmer"], draft["english"], limit=TELEGRAM_MESSAGE_LIMIT
        )
        try:
            result = await self._ctx.publisher(text)
        except Exception as exc:  # noqa: BLE001 - action failures are values, not exceptions
            return {"status": "error", "detail": str(exc)}
        if isinstance(result, dict) and (result.get("status") == "error" or "error" in result):
            return {"status": "error", "detail": str(result.get("detail") or result.get("error"))}
        return {"status": "posted", "commune_ids": requested}

    async def simulate_basin_scenario(
        self,
        station_deltas_m: dict[str, float] | None = None,
        province_rain_deltas_mm: dict[str, float] | None = None,
        crop_stage: str = "RIPENING",
    ) -> dict:
        """What-if re-run of the live rule engine; compact summary for the LLM."""
        try:
            stage = CropStage(str(crop_stage or "RIPENING").strip().upper())
            stations_delta = _as_delta_map(station_deltas_m)
            rain_delta = _as_delta_map(province_rain_deltas_mm)
            # Fail fast before loading basin inputs; the simulator re-checks.
            validate_scenario_deltas(stations_delta, rain_delta)
        except (ValueError, KeyError, TypeError) as exc:
            return {"error": f"invalid arguments: {exc}"}
        (
            communes,
            snapshots,
            weather,
            forecasts,
            calibrations,
        ) = await self._ctx.pipeline.basin_inputs_with_calibrations()
        try:
            result = simulate_basin_scenario(
                communes,
                snapshots,
                weather,
                flood_forecasts_by_station=forecasts,
                station_deltas_m=stations_delta,
                province_rain_deltas_mm=rain_delta,
                crop_stage=stage,
                calibrations_by_commune=calibrations,
            )
        except ValueError as exc:
            return {"error": str(exc)}
        canonical_stations = _resolve_station_deltas(snapshots, stations_delta)
        canonical_rain = {
            name: delta for name, delta in _resolve_province_deltas(communes, rain_delta).values()
        }
        self.last_scenario = {
            "request": {
                "station_deltas_m": canonical_stations,
                "province_rain_deltas_mm": canonical_rain,
                "crop_stage": stage.value,
            },
            "result": result.model_dump(mode="json"),
        }
        return {
            "description": result.description,
            "execution_ms": result.execution_ms,
            "communes_evaluated": result.communes_evaluated,
            "baseline_counts": result.baseline_counts,
            "scenario_counts": result.scenario_counts,
            "escalated_count": result.escalated_count,
            # `*_m` keys let the grounding guard verify cited levels and margins.
            "station_overrides": [
                {
                    "station_id": sid,
                    "station_name": snapshots[sid].name,
                    "baseline_level_m": round(snapshots[sid].level_m, 2),
                    "delta_m": round(delta, 2),
                    "scenario_level_m": round(snapshots[sid].level_m + delta, 2),
                    "alarm_stage_m": snapshots[sid].alarm_stage_m,
                    "flood_stage_m": snapshots[sid].flood_stage_m,
                }
                for sid, delta in canonical_stations.items()
            ],
            "top_escalations": [
                d.model_dump(mode="json") for d in result.top_escalations[:_TOOL_TOP_N]
            ],
            "harvest_triage": [
                i.model_dump(mode="json") for i in result.harvest_triage[:_TOOL_TOP_N]
            ],
            "provenance_tags": result.provenance_tags,
            "note": (
                "Rule-engine re-run with overridden inputs, not a hydrodynamic model. "
                "Cite the provenance tags."
            ),
        }

    async def get_harvest_triage(
        self, crop_stage: str = "RIPENING", min_tier: str = "ADVISORY", limit: int = 10
    ) -> dict:
        """Ranked urgent communes from stored risk rows with primary actions."""
        try:
            stage = CropStage(str(crop_stage or "RIPENING").strip().upper())
            tier = RiskTier(str(min_tier or "ADVISORY").strip().upper())
        except ValueError as exc:
            return {"error": str(exc)}
        risks = await self._ctx.repo.risk_map()
        items = build_harvest_triage(
            self._ctx.gazetteer.all_communes(),
            risks,
            crop_stage=stage,
            min_tier=tier,
            limit=max(1, min(int(limit or 10), 50)),
        )
        return {
            "items": [item.model_dump(mode="json") for item in items],
            "count": len(items),
            "crop_stage": stage.value,
            "min_tier": tier.value,
            # Basin-wide stored tiers, so a summary can cite "N communes Normal".
            "current_counts": {
                t.value: sum(1 for r in risks if r.tier == t) for t in RiskTier
            },
        }
