"""Deterministic bilingual daily digest and weekly stage-advance reminders (IMP-10).

Renders today's persisted risk rows (the same `repo.risk_map()` source the
risk-map endpoint serves): tier counts, the top elevated communes with direct
commune deeplinks and plain-language timing/outlook, a stale-telemetry note when
any station is degraded, Cambodia local time, and `Mekong Pulse (មេគង្គភលស៍)`
branding. Khmer first (100% Khmer), English second (100% English).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .agronomy import cambodia_today, stage_for_planting_date
from .bulletin import BRAND_WRITTEN, commune_deeplink, format_cambodia_time
from .config import Settings
from .models import CommuneRisk, CropStage, CropType, RiskTier, Subscription
from .repository import Repository
from .stations import load_stations

TOP_ELEVATED = 10

_STAGE_ORDER = (
    CropStage.TILLERING,
    CropStage.VEGETATIVE,
    CropStage.FLOWERING,
    CropStage.RIPENING,
)
_TIER_EN_TITLE = {
    RiskTier.NORMAL: "Normal",
    RiskTier.ADVISORY: "Advisory",
    RiskTier.WARNING: "Warning",
    RiskTier.DANGER: "Danger",
}
_CONF_LEVEL_KH = {"high": "ខ្ពស់", "medium": "មធ្យម", "low": "ទាប"}
_CONF_LEVEL_EN = {"high": "High", "medium": "Medium", "low": "Low"}


@dataclass(frozen=True)
class StageAdvance:
    """A rice subscription whose growth stage has advanced since its stored value."""

    subscription: Subscription
    previous_stage: CropStage | None
    suggested_stage: CropStage
    days_since_planting: int


def find_stage_advances(
    subscriptions: list[Subscription],
    today: date | None = None,
) -> list[StageAdvance]:
    """Return rice subscriptions whose stage advanced from their stored `crop_stage`."""
    ref = today or cambodia_today()
    advances: list[StageAdvance] = []
    for sub in subscriptions:
        if sub.crop_type is not CropType.RICE or sub.planting_date is None:
            continue
        days = (ref - sub.planting_date).days
        if days < 0:
            continue
        suggested = stage_for_planting_date(sub.planting_date, ref)
        if suggested is None:
            continue
        if sub.crop_stage is not None and _STAGE_ORDER.index(suggested) <= _STAGE_ORDER.index(
            sub.crop_stage
        ):
            continue
        advances.append(
            StageAdvance(
                subscription=sub,
                previous_stage=sub.crop_stage,
                suggested_stage=suggested,
                days_since_planting=days,
            )
        )
    return advances


async def build_digest(repo: Repository, settings: Settings) -> tuple[str, str]:
    """(khmer, english) digest text built only from persisted rows."""
    risks = await repo.risk_map()
    counts = {tier: 0 for tier in RiskTier}
    for risk in risks:
        counts[risk.tier] += 1

    elevated_all = [r for r in risks if r.tier.at_least(RiskTier.ADVISORY)]
    elevated = sorted(
        elevated_all,
        key=lambda r: (-r.tier.severity, -r.score, r.lead_time_hours or 10**9, r.commune_code),
    )[:TOP_ELEVATED]

    roster = load_stations(str(settings.data_dir))
    stale = 0
    for station_id in roster:
        snapshot = await repo.latest_observation(station_id)
        if snapshot is not None and (snapshot.is_stale_fallback or snapshot.source != "live"):
            stale += 1

    time_kh, time_en = format_cambodia_time()
    return (
        _khmer(time_kh, counts, elevated, len(elevated_all), stale, settings.web_base_url),
        _english(time_en, counts, elevated, len(elevated_all), stale, settings.web_base_url),
    )


def _counts_line(counts: dict[RiskTier, int], *, khmer: bool) -> str:
    parts = [
        f"{tier.emoji} {tier.label_kh if khmer else _TIER_EN_TITLE[tier]} {counts[tier]}"
        for tier in RiskTier
    ]
    return " · ".join(parts)


def _khmer(
    stamp_kh: str,
    counts: dict[RiskTier, int],
    elevated: list[CommuneRisk],
    total_elevated: int,
    stale: int,
    dashboard: str,
) -> str:
    base = dashboard.rstrip("/")
    lines = [
        "📣 **របាយការណ៍ប្រចាំថ្ងៃស្ថានភាពទឹកជំនន់**",
        f"សង្ខេបកម្រិតហានិភ័យ៖ {_counts_line(counts, khmer=True)}",
    ]
    if elevated:
        lines.append("")
        lines.append(f"**ឃុំដែលត្រូវតាមដាន ({total_elevated})**")
        for risk in elevated:
            url = commune_deeplink(dashboard, risk.commune_code, locale="km")
            details: list[str] = [f"{risk.tier.emoji} **{risk.tier.label_kh}**"]
            if risk.lead_time_hours is not None:
                details.append(f"ទឹកអាចមកដល់ក្នុងប្រហែល {risk.lead_time_hours} ម៉ោងទៀត")
            if risk.forecast_tier is not None:
                days = risk.forecast_lead_days or risk.forecast_horizon_days
                details.append(
                    f"ទំនោរ {risk.forecast_horizon_days} ថ្ងៃ៖ "
                    f"{risk.forecast_tier.emoji} {risk.forecast_tier.label_kh} (ក្នុងប្រហែល {days} ថ្ងៃ)"
                )
            if risk.confidence_score is not None:
                lvl = _CONF_LEVEL_KH.get(risk.confidence_level or "", "")
                suffix = f" ({lvl})" if lvl else ""
                details.append(f"ភាពជឿជាក់ {risk.confidence_score}%{suffix}")
            lines.append(f"• [ឃុំ{risk.commune_name_kh}]({url})៖ {' · '.join(details)}")
        if total_elevated > len(elevated):
            lines.append(f"• … និង {total_elevated - len(elevated)} ឃុំផ្សេងទៀត")
    else:
        lines.append("")
        lines.append("• ស្ថានភាពទឹកទូទាំងប្រទេសមានសុវត្ថិភាព គ្មានឃុំកម្រិតប្រុងប្រយ័ត្នឡើងទេ។")
    if stale:
        lines.append(f"• ⚠️ ស្ថានីយ៍ចំនួន {stale} កំពុងប្រើទិន្នន័យប៉ាន់ស្មាន")
    lines.append("")
    lines.append(f"🗺 [មើលផែនទីទឹកជំនន់ទាំងមូល]({base}/km/)")
    lines.append(f"_{BRAND_WRITTEN} · {stamp_kh}_")
    return "\n".join(lines)


def _english(
    stamp_en: str,
    counts: dict[RiskTier, int],
    elevated: list[CommuneRisk],
    total_elevated: int,
    stale: int,
    dashboard: str,
) -> str:
    base = dashboard.rstrip("/")
    lines = [
        "📣 **Daily Flood Status Digest**",
        f"Risk summary: {_counts_line(counts, khmer=False)}",
    ]
    if elevated:
        lines.append("")
        lines.append(f"**Communes to watch ({total_elevated})**")
        for risk in elevated:
            url = commune_deeplink(dashboard, risk.commune_code, locale="en")
            details: list[str] = [f"{risk.tier.emoji} **{_TIER_EN_TITLE[risk.tier]}**"]
            if risk.lead_time_hours is not None:
                details.append(f"water may arrive in ~{risk.lead_time_hours}h")
            if risk.forecast_tier is not None:
                days = risk.forecast_lead_days or risk.forecast_horizon_days
                details.append(
                    f"{risk.forecast_horizon_days}-day outlook: "
                    f"{risk.forecast_tier.emoji} {_TIER_EN_TITLE[risk.forecast_tier]} (in ~{days}d)"
                )
            if risk.confidence_score is not None:
                lvl = _CONF_LEVEL_EN.get(risk.confidence_level or "", "")
                suffix = f" ({lvl})" if lvl else ""
                details.append(f"reliability {risk.confidence_score}%{suffix}")
            lines.append(f"• [{risk.commune_name_en} Commune]({url}): {' · '.join(details)}")
        if total_elevated > len(elevated):
            lines.append(f"• … and {total_elevated - len(elevated)} more communes")
    else:
        lines.append("")
        lines.append("• All monitored communes are normal with no active advisories.")
    if stale:
        lines.append(f"• ⚠️ {stale} station(s) currently using estimated/fallback readings")
    lines.append("")
    lines.append(f"🗺 [Open full flood dashboard]({base}/en/)")
    lines.append(f"_{BRAND_WRITTEN} · {stamp_en}_")
    return "\n".join(lines)
