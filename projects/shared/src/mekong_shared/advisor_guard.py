"""Deterministic grounding guard for advisor replies (INV-01).

An LLM reply may only state a risk tier or a water level in metres when
that turn's risk tools returned it. `check_grounding` is a pure rule over the
reply text and the recorded tool calls; `official_status_text` builds the
replacement from stored risk rows (same templates as `draft_status_update`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from typing import Any, Protocol

from .adk_tools import AdvisorTools, _status_line_en, _status_line_kh
from .models import RiskTier

MAX_OFFICIAL_LINES = 3

# Tools whose results carry tiers or water levels a reply may cite.
RISK_TOOLS = frozenset(
    {
        "get_station_telemetry",
        "evaluate_crop_directive",
        "get_commune_risk",
        "get_commune_evidence",
        "draft_status_update",
        "synthesize_voice_bulletin",
        "simulate_basin_scenario",
        "get_harvest_triage",
    }
)

REASON_NO_RISK_TOOL = "risk claim without a risk tool call"
REASON_TIER_MISMATCH = "tier not found in tool results"
REASON_LEVEL_MISMATCH = "water level not found in tool results"

_EN_TIER = re.compile(r"\b(normal|advisory|warning|danger)\b", re.IGNORECASE)
# Khmer tier vocabulary from RiskTier.label_kh, bulletin headings and km.json
# `Tier`. Very common verbs such as តាមដាន ("monitor") are left out on purpose.
_KH_TIER_TERMS: dict[str, RiskTier] = {
    "សុវត្ថិភាព": RiskTier.NORMAL,
    "ស្ថានភាពធម្មតា": RiskTier.NORMAL,
    "ស្ថានភាពទឹកធម្មតា": RiskTier.NORMAL,
    "កម្រិតធម្មតា": RiskTier.NORMAL,
    "ប្រុងប្រយ័ត្ន": RiskTier.ADVISORY,
    "ព្រមាន": RiskTier.WARNING,
    "គ្រោះថ្នាក់": RiskTier.DANGER,
    "អាសន្ន": RiskTier.DANGER,
}
_METRES = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:m(?![a-zA-Z0-9²³])|metres?\b|meters?\b|ម៉ែត្រ)"
)
_KH_DIGITS = str.maketrans("០១២៣៤៥៦៧៨៩", "0123456789")
_LEVEL_TOLERANCE_M = 0.051  # a reply may round a level to one decimal


class _RecordedCall(Protocol):
    name: str
    args: dict
    status: str
    result: Any


# A tier word directly followed by a metre value names a gauge threshold
# ("warning level 9.5 m", "កម្រិតព្រមាន ៩.៥ ម៉ែត្រ"), not the commune's tier.
# The metre value itself is still checked by `level_claims`.
_THRESHOLD_NAME = re.compile(
    r"(?:\b(?:normal|advisory|warning|danger)\b|"
    + "|".join(_KH_TIER_TERMS)
    + r")[^\d.,;:!?។\n]{0,15}\d+(?:\.\d+)?\s*(?:m(?![a-zA-Z0-9²³])|metres?\b|meters?\b|ម៉ែត្រ)",
    re.IGNORECASE,
)


_TIER_WORD = (
    r"(?:\b(?:normal|advisory|warning|danger)\b|" + "|".join(_KH_TIER_TERMS) + r")"
)
_ZERO = r"0+(?![\d.,]\d)(?!\d)"
# An explicit zero count names a tier only to say no commune is in it
# ("Warning: 0 → 0", "**Danger**: 0", "WARNING remains 0", "0 DANGER", "no DANGER",
# "ព្រមាន 0", "គ្មាន...គ្រោះថ្នាក់", or a markdown table row whose every count is
# zero: "| **Danger** | 0 | 0 |"). It is not a tier claim, so it is stripped first.
# "0 → 3" and "| Danger | 0 | 2 |" keep their tier: a non-zero count follows.
_ZERO_COUNT = re.compile(
    rf"\|\s*(?:\*\*)?{_TIER_WORD}(?:\*\*)?\s*\|(?:\s*{_ZERO}\s*\|)+(?!\s*\d)"
    rf"|{_TIER_WORD}(?:\*\*)?\s*[:=\-–—(]?\s*(?:\b(?:remains?|stays?|is|at)\b\s*){{0,2}}"
    rf"(?:communes?\s*)?{_ZERO}(?:\s*(?:→|->|\bto\b)\s*{_ZERO}|(?!\s*(?:→|->|\bto\b)\s*\d))"
    rf"|(?<![\d.,]){_ZERO}\s+{_TIER_WORD}"
    rf"|\b(?:no|zero)\s+{_TIER_WORD}"
    rf"|គ្មាន[^\d.,;:!?។\n]{{0,20}}?{_TIER_WORD}",
    re.IGNORECASE,
)


def tier_claims(text: str) -> set[RiskTier]:
    text = _THRESHOLD_NAME.sub(" ", text.translate(_KH_DIGITS))
    text = _ZERO_COUNT.sub(" ", text)
    tiers = {RiskTier(match.upper()) for match in _EN_TIER.findall(text)}
    tiers |= {tier for term, tier in _KH_TIER_TERMS.items() if term in text}
    return tiers


def level_claims(text: str) -> list[float]:
    return [float(value) for value in _METRES.findall(text.translate(_KH_DIGITS))]


def _walk(value: Any, key: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(value, dict):
        for child_key, child in value.items():
            yield from _walk(child, str(child_key))
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child, key)
    else:
        yield key, value


def _grounded_levels(results: Sequence[Any]) -> set[float]:
    """Metre values from `*_m` fields and metre mentions in tool text, plus their differences."""
    levels: set[float] = set()
    for key, value in _walk(list(results)):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and key.endswith("_m"):
            levels.add(float(value))
        elif isinstance(value, str):
            levels.update(level_claims(value))
    return levels | {abs(a - b) for a in levels for b in levels}


def _grounded_tiers(results: Sequence[Any]) -> set[RiskTier]:
    """Tier values from `*tier` fields and count summary dicts; text-only results count by wording.

    Free text inside a structured result (e.g. a bulletin saying "above warning
    level") does not ground a tier: only the result's tier fields and explicit
    tier-count maps (`baseline_counts`, `scenario_counts`) do.
    """
    tiers: set[RiskTier] = set()
    for result in results:
        fields = [
            value
            for key, value in _walk(result)
            if key.endswith("tier") and value in RiskTier.__members__
        ]
        if isinstance(result, dict):
            for counts_key in ("baseline_counts", "scenario_counts"):
                counts = result.get(counts_key)
                if isinstance(counts, dict):
                    # A zero count proves no commune is at that tier: never ground it.
                    fields.extend(
                        tier_key
                        for tier_key, count in counts.items()
                        if tier_key in RiskTier.__members__
                        and isinstance(count, int)
                        and not isinstance(count, bool)
                        and count > 0
                    )
        if fields:
            tiers.update(RiskTier(value) for value in fields)
        else:
            tiers |= tier_claims(json.dumps(result, ensure_ascii=False, default=str))
    return tiers


def check_grounding(reply: str, calls: Sequence[_RecordedCall]) -> str | None:
    """Return why the reply is ungrounded, or None when every claim is backed by a tool result."""
    claimed_tiers = tier_claims(reply)
    claimed_levels = level_claims(reply)
    if not claimed_tiers and not claimed_levels:
        return None
    results = [
        call.result
        for call in calls
        if call.name in RISK_TOOLS and call.status == "ok" and call.result is not None
    ]
    if not results:
        return REASON_NO_RISK_TOOL
    if claimed_tiers - _grounded_tiers(results):
        return REASON_TIER_MISMATCH
    grounded = _grounded_levels(results)
    for level in claimed_levels:
        if not any(abs(level - known) <= _LEVEL_TOLERANCE_M for known in grounded):
            return REASON_LEVEL_MISMATCH
    return None


def commune_codes(calls: Sequence[_RecordedCall], hint: str | None = None) -> list[str]:
    """Commune codes in play this turn: the caller's hint first, then tool args/results."""
    codes: list[str] = [hint] if hint else []
    for call in calls:
        for source in (call.args, call.result):
            for key, value in _walk(source):
                if key in ("commune_id", "commune_code", "commune_ids") and isinstance(value, str):
                    codes.append(value)
    return list(dict.fromkeys(codes))


async def official_status_text(tools: AdvisorTools, codes: Sequence[str]) -> str:
    """Bilingual replacement reply: a note plus the stored official tier line per commune."""
    ctx = tools._ctx
    web_base_url = ctx.pipeline.settings.web_base_url
    lines_kh: list[str] = []
    lines_en: list[str] = []
    for code in list(codes)[:MAX_OFFICIAL_LINES]:
        risk = await ctx.repo.get_commune_risk(code)
        if risk is None:
            continue
        commune = ctx.gazetteer.get(code)
        lines_kh.append(_status_line_kh(risk, commune, web_base_url))
        lines_en.append(_status_line_en(risk, commune, web_base_url))
    if lines_kh:
        kh = "ស្ថានភាពផ្លូវការ៖\n" + "\n".join(lines_kh)
        en = "Official status:\n" + "\n".join(lines_en)
    else:
        kh = "សូមសួរអំពីឃុំជាក់លាក់ ដើម្បីទទួលបានស្ថានភាពផ្លូវការ។"
        en = "Ask about a specific commune to get its official status."
    return (
        "⚠️ ចម្លើយមានព័ត៌មានហានិភ័យដែលមិនអាចផ្ទៀងផ្ទាត់ជាមួយទិន្នន័យ Mekong Pulse បាន "
        f"ដូច្នេះត្រូវបានដកចេញ។\n{kh}\n\n"
        "⚠️ The answer contained risk details that could not be verified against "
        f"Mekong Pulse data, so they were withheld.\n{en}"
    )
