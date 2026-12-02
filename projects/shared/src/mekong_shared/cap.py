"""OASIS CAP 1.2 alert generator and validator (EWS1294-compatible).

Turns one approved commune risk assessment into a Common Alerting Protocol 1.2
document with paired Khmer (km-KH) and English (en-US) <info> blocks, and
validates CAP XML structurally against the 1.2 spec's required elements and
enumerations. Pure functions: no I/O, no network.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, timezone

from pydantic import BaseModel, Field

from .models import AgentRun, AgentRunStatus, Commune, CommuneRisk, Directive, RiskTier

CAP_NAMESPACE = "urn:oasis:names:tc:emergency:cap:1.2"
_NS = f"{{{CAP_NAMESPACE}}}"
_CAMBODIA_TZ = timezone(timedelta(hours=7))

# CAP 1.2 enumerations (OASIS CAP v1.2 §3.2).
CAP_STATUSES = {"Actual", "Exercise", "System", "Test", "Draft"}
CAP_MSG_TYPES = {"Alert", "Update", "Cancel", "Ack", "Error"}
CAP_SCOPES = {"Public", "Restricted", "Private"}
CAP_CATEGORIES = {
    "Geo",
    "Met",
    "Safety",
    "Security",
    "Rescue",
    "Fire",
    "Health",
    "Env",
    "Transport",
    "Infra",
    "CBRNE",
    "Other",
}
CAP_URGENCIES = {"Immediate", "Expected", "Future", "Past", "Unknown"}
CAP_SEVERITIES = {"Extreme", "Severe", "Moderate", "Minor", "Unknown"}
CAP_CERTAINTIES = {"Observed", "Likely", "Possible", "Unlikely", "Unknown"}
CAP_RESPONSE_TYPES = {
    "Shelter",
    "Evacuate",
    "Prepare",
    "Execute",
    "Avoid",
    "Monitor",
    "Assess",
    "AllClear",
    "None",
}
# Statuses this generator will emit; System/Draft are not public broadcasts.
BUILDABLE_STATUSES = {"Actual", "Exercise", "Test"}

_REQUIRED_ROOT = ("identifier", "sender", "sent", "status", "msgType", "scope")
_REQUIRED_INFO = ("category", "event", "urgency", "severity", "certainty", "headline")
# CAP 1.2 §3.3.2: DateTime with explicit numeric offset; "Z" is not permitted.
_CAP_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
# Identifier/sender must not contain spaces, commas, or restricted characters (< &).
_CAP_TOKEN_RE = re.compile(r"^[^\s,<&]+$")

# Tier -> (urgency, severity, certainty, responseType).
_TIER_CAP = {
    RiskTier.DANGER: ("Immediate", "Extreme", "Observed", "Execute"),
    RiskTier.WARNING: ("Expected", "Severe", "Likely", "Prepare"),
    RiskTier.ADVISORY: ("Future", "Moderate", "Possible", "Monitor"),
    RiskTier.NORMAL: ("Past", "Minor", "Unlikely", "AllClear"),
}

_SENDER_NAME = {
    "km-KH": "MekongPulse ប្រព័ន្ធតាមដានទឹកជំនន់",
    "en-US": "MekongPulse Flood Watch",
}
_EVENT = {"km-KH": "ហានិភ័យទឹកជំនន់", "en-US": "Flood risk"}
_AUDIO_DESC = {
    "km-KH": "សារជាសំឡេងភាសាខ្មែរ",
    "en-US": "Khmer voice bulletin (MP3)",
}


class CapValidationResult(BaseModel):
    valid: bool
    errors: list[str]
    identifier: str | None = None
    status: str | None = None
    info_languages: list[str] = Field(default_factory=list)


def cap_datetime(value: datetime) -> str:
    """Format as CAP DateTime in Cambodia time: YYYY-MM-DDTHH:MM:SS+07:00.

    Naive datetimes are treated as UTC.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(_CAMBODIA_TZ).replace(microsecond=0).isoformat()


def cap_parameters_for(risk: CommuneRisk) -> tuple[str, str, str]:
    """CAP (urgency, severity, certainty) for a risk.

    DANGER is `Observed` only when the flood condition is already present at
    the commune (0h lead time on live telemetry); otherwise it is forecast-
    driven and reported as `Likely`.
    """
    urgency, severity, certainty, _ = _TIER_CAP[risk.tier]
    if risk.tier is RiskTier.DANGER and not (
        risk.lead_time_hours == 0 and not risk.estimated
    ):
        certainty = "Likely"
    return urgency, severity, certainty


def _sub(parent: ET.Element, tag: str, text: str | None = None) -> ET.Element:
    el = ET.SubElement(parent, _NS + tag)
    if text is not None:
        el.text = text
    return el


def _valid_closed_polygon(points: list[tuple[float, float]] | None) -> bool:
    return bool(points) and len(points) >= 4 and tuple(points[0]) == tuple(points[-1])


def build_cap_alert_xml(
    commune: Commune,
    risk: CommuneRisk,
    directives: list[Directive],
    khmer_text: str,
    english_text: str | None = None,
    audio_url: str | None = None,
    identifier: str | None = None,
    sender: str = "mekongpulse@bytelab.kh",
    status: str = "Actual",
    msg_type: str = "Alert",
    approved_by: str | None = None,
    sent_at: datetime | None = None,
    expires_hours: int = 24,
    boundary_polygon: list[tuple[float, float]] | None = None,
) -> str:
    """Build a CAP 1.2 alert XML document (UTF-8 string with XML declaration).

    `boundary_polygon` is a list of (lat, lng) pairs; it is emitted only when it
    is a valid closed ring (>= 4 points, first == last), otherwise the area
    falls back to a 3 km circle around the commune centroid.
    """
    if status not in BUILDABLE_STATUSES:
        raise ValueError(
            f"status must be one of {sorted(BUILDABLE_STATUSES)}, got {status!r}"
        )
    if msg_type not in CAP_MSG_TYPES:
        raise ValueError(
            f"msg_type must be one of {sorted(CAP_MSG_TYPES)}, got {msg_type!r}"
        )
    if expires_hours <= 0:
        raise ValueError("expires_hours must be positive")
    if not _CAP_TOKEN_RE.match(sender):
        raise ValueError(
            f"sender must not contain spaces, commas, '<' or '&': {sender!r}"
        )

    sent = sent_at or datetime.now(UTC)
    sent_str = cap_datetime(sent)
    expires_str = cap_datetime(sent + timedelta(hours=expires_hours))
    if identifier is None:
        stamp = cap_datetime(sent)[:19].replace("-", "").replace(":", "")
        identifier = f"mekongpulse-{commune.code}-{risk.tier.value}-{stamp}"
    if not _CAP_TOKEN_RE.match(identifier):
        raise ValueError(
            f"identifier must not contain spaces, commas, '<' or '&': {identifier!r}"
        )

    urgency, severity, certainty = cap_parameters_for(risk)
    response_type = _TIER_CAP[risk.tier][3]
    ordered = sorted(directives, key=lambda d: d.priority)
    english_description = english_text or (
        f"{risk.tier.value} flood risk for {commune.name_en} commune (score {risk.score}/100)."
        + (f" Drivers: {'; '.join(risk.drivers)}." if risk.drivers else "")
    )

    alert = ET.Element(_NS + "alert")
    _sub(alert, "identifier", identifier)
    _sub(alert, "sender", sender)
    _sub(alert, "sent", sent_str)
    _sub(alert, "status", status)
    _sub(alert, "msgType", msg_type)
    _sub(alert, "scope", "Public")
    if approved_by:
        _sub(
            alert,
            "note",
            f"Approved for release by watch officer {approved_by} (human-in-the-loop).",
        )

    province_en = commune.province_en or risk.province
    texts = {
        "km-KH": {
            "headline": f"{risk.tier.label_kh}៖ ហានិភ័យទឹកជំនន់ ឃុំ{commune.name_kh}"
            + (f" ខេត្ត{commune.province_kh}" if commune.province_kh else ""),
            "description": khmer_text,
            "instruction": "\n".join(d.instruction_kh for d in ordered),
            "area": ", ".join(
                p
                for p in (
                    f"ឃុំ{commune.name_kh}",
                    commune.district_kh,
                    commune.province_kh,
                )
                if p
            ),
        },
        "en-US": {
            "headline": f"{risk.tier.value} flood risk: {commune.name_en} commune"
            + (f", {province_en}" if province_en else ""),
            "description": english_description,
            "instruction": "\n".join(d.instruction_en for d in ordered),
            "area": ", ".join(
                p
                for p in (
                    f"{commune.name_en} commune",
                    commune.district_en,
                    province_en,
                )
                if p
            ),
        },
    }
    params = {
        "commune_code": commune.code,
        "risk_tier": risk.tier.value,
        "risk_score": str(risk.score),
        "station_id": risk.station_id or "unknown",
        "lead_time_hours": str(risk.lead_time_hours)
        if risk.lead_time_hours is not None
        else "unknown",
    }

    for lang, t in texts.items():
        info = _sub(alert, "info")
        _sub(info, "language", lang)
        _sub(info, "category", "Met")
        _sub(info, "event", _EVENT[lang])
        _sub(info, "responseType", response_type)
        _sub(info, "urgency", urgency)
        _sub(info, "severity", severity)
        _sub(info, "certainty", certainty)
        _sub(info, "expires", expires_str)
        _sub(info, "senderName", _SENDER_NAME[lang])
        _sub(info, "headline", t["headline"])
        _sub(info, "description", t["description"])
        if t["instruction"]:
            _sub(info, "instruction", t["instruction"])
        for name, value in params.items():
            p = _sub(info, "parameter")
            _sub(p, "valueName", name)
            _sub(p, "value", value)
        if audio_url:
            res = _sub(info, "resource")
            _sub(res, "resourceDesc", _AUDIO_DESC[lang])
            _sub(res, "mimeType", "audio/mpeg")
            _sub(res, "uri", audio_url)
        area = _sub(info, "area")
        _sub(area, "areaDesc", t["area"])
        if _valid_closed_polygon(boundary_polygon):
            _sub(
                area,
                "polygon",
                " ".join(f"{lat},{lng}" for lat, lng in boundary_polygon or []),
            )
        elif commune.lat is not None and commune.lng is not None:
            _sub(area, "circle", f"{commune.lat},{commune.lng} 3.0")
        geocode = _sub(area, "geocode")
        _sub(geocode, "valueName", "MEF_COMMUNE_CODE")
        _sub(geocode, "value", commune.code)

    ET.indent(alert, space="  ")
    return ET.tostring(
        alert, encoding="UTF-8", xml_declaration=True, default_namespace=CAP_NAMESPACE
    ).decode("utf-8")


def _text(parent: ET.Element, tag: str) -> str | None:
    el = parent.find(_NS + tag)
    if el is None or el.text is None:
        return None
    return el.text.strip() or None


def validate_cap_xml(xml_str: str) -> CapValidationResult:
    """Structurally validate a CAP 1.2 alert (required elements + enumerations)."""
    try:
        root = ET.fromstring(xml_str.encode("utf-8"))
    except ET.ParseError as exc:
        return CapValidationResult(valid=False, errors=[f"XML parse error: {exc}"])

    errors: list[str] = []
    if root.tag != _NS + "alert":
        errors.append(f"root element must be {{{CAP_NAMESPACE}}}alert, got {root.tag}")
        return CapValidationResult(valid=False, errors=errors)

    values = {tag: _text(root, tag) for tag in _REQUIRED_ROOT}
    for tag, value in values.items():
        if value is None:
            errors.append(f"missing or empty <{tag}>")
    for tag in ("identifier", "sender"):
        if values[tag] is not None and not _CAP_TOKEN_RE.match(values[tag] or ""):
            errors.append(f"<{tag}> contains spaces, commas or restricted characters")
    if values["sent"] is not None and not _CAP_DATETIME_RE.match(values["sent"] or ""):
        errors.append(
            f"<sent> is not a CAP DateTime (YYYY-MM-DDThh:mm:ss±hh:mm): {values['sent']}"
        )
    for tag, allowed in (
        ("status", CAP_STATUSES),
        ("msgType", CAP_MSG_TYPES),
        ("scope", CAP_SCOPES),
    ):
        if values[tag] is not None and values[tag] not in allowed:
            errors.append(f"<{tag}> {values[tag]!r} not in {sorted(allowed)}")

    infos = root.findall(_NS + "info")
    languages: list[str] = []
    if not infos:
        errors.append("at least one <info> block is required")
    for i, info in enumerate(infos):
        where = f"info[{i}]"
        languages.append(_text(info, "language") or "en-US")
        for tag in _REQUIRED_INFO:
            if _text(info, tag) is None:
                errors.append(f"{where}: missing or empty <{tag}>")
        for cat in info.findall(_NS + "category"):
            if (cat.text or "").strip() not in CAP_CATEGORIES:
                errors.append(f"{where}: <category> {cat.text!r} not a CAP category")
        for tag, allowed in (
            ("urgency", CAP_URGENCIES),
            ("severity", CAP_SEVERITIES),
            ("certainty", CAP_CERTAINTIES),
        ):
            value = _text(info, tag)
            if value is not None and value not in allowed:
                errors.append(f"{where}: <{tag}> {value!r} not in {sorted(allowed)}")
        for rt in info.findall(_NS + "responseType"):
            if (rt.text or "").strip() not in CAP_RESPONSE_TYPES:
                errors.append(
                    f"{where}: <responseType> {rt.text!r} not a CAP response type"
                )
        for tag in ("effective", "onset", "expires"):
            value = _text(info, tag)
            if value is not None and not _CAP_DATETIME_RE.match(value):
                errors.append(f"{where}: <{tag}> is not a CAP DateTime: {value}")
        areas = info.findall(_NS + "area")
        if not areas:
            errors.append(f"{where}: at least one <area> is required")
        for j, area in enumerate(areas):
            if _text(area, "areaDesc") is None:
                errors.append(f"{where}.area[{j}]: missing or empty <areaDesc>")
            located = any(
                area.find(_NS + tag) is not None
                for tag in ("geocode", "circle", "polygon")
            )
            if not located:
                errors.append(
                    f"{where}.area[{j}]: needs <geocode>, <circle> or <polygon>"
                )
            for poly in area.findall(_NS + "polygon"):
                pairs = (poly.text or "").split()
                if len(pairs) < 4 or pairs[0] != pairs[-1]:
                    errors.append(
                        f"{where}.area[{j}]: <polygon> must be a closed ring of >= 4 points"
                    )

    return CapValidationResult(
        valid=not errors,
        errors=errors,
        identifier=values["identifier"],
        status=values["status"],
        info_languages=languages,
    )


# ---- public CAP Atom feed (RFC 4287) ----------------------------------------

ATOM_NAMESPACE = "http://www.w3.org/2005/Atom"
_ATOM_SUMMARY_MAX = 280


def _atom(
    parent: ET.Element, tag: str, text: str | None = None, *, attrs: dict | None = None
) -> ET.Element:
    el = ET.SubElement(parent, tag, attrs or {})
    if text is not None:
        el.text = text
    return el


def _rfc3339(value: datetime) -> str:
    """RFC 3339 UTC timestamp (naive datetimes are treated as UTC)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_time(run: AgentRun) -> datetime:
    return run.approved_at or run.published_at or run.created_at


def _atom_summary(run: AgentRun) -> str:
    text = " ".join((run.draft_english or run.draft_khmer or "").split())
    if len(text) > _ATOM_SUMMARY_MAX:
        text = text[: _ATOM_SUMMARY_MAX - 1].rstrip() + "…"
    return text


def build_cap_atom_feed(
    runs: Sequence[AgentRun],
    *,
    base_url: str,
    feed_url: str | None = None,
    updated_at: datetime | None = None,
    web_base_url: str | None = None,
) -> str:
    """Atom 1.0 index of published CAP alerts, newest first.

    Only published runs carrying both `cap_xml` and `cap_identifier` are listed;
    each entry links to `{base_url}/api/v1/cap/{identifier}.xml` as
    `application/cap+xml`. An empty `runs` still yields a valid feed. The
    feed-level `text/html` alternate link points at `web_base_url` (the public
    web app) when given, else at `base_url`.
    """
    base = base_url.rstrip("/")
    self_url = feed_url or f"{base}/api/v1/cap/feed.xml"
    web_home = (web_base_url or base).rstrip("/")
    published = sorted(
        (
            r for r in runs
            if r.status == AgentRunStatus.PUBLISHED and r.cap_xml and r.cap_identifier
        ),
        key=lambda r: (_run_time(r), r.id),
        reverse=True,
    )
    if updated_at is None:
        updated_at = _run_time(published[0]) if published else datetime.now(UTC)

    # Plain local names + an explicit default xmlns: ElementTree's
    # `default_namespace` rejects the unqualified attributes Atom links need.
    feed = ET.Element("feed", {"xmlns": ATOM_NAMESPACE})
    _atom(feed, "id", self_url)
    _atom(feed, "title", "MekongPulse CAP flood alerts")
    _atom(feed, "subtitle", "Officer-approved CAP 1.2 flood alerts for the Cambodian Mekong basin")
    _atom(feed, "updated", _rfc3339(updated_at))
    author = _atom(feed, "author")
    _atom(author, "name", "MekongPulse")
    _atom(feed, "link", attrs={"rel": "self", "type": "application/atom+xml", "href": self_url})
    _atom(feed, "link", attrs={"rel": "alternate", "type": "text/html", "href": web_home})

    for run in published:
        place = run.commune_name_en or run.commune_name_kh or run.commune_code
        entry = _atom(feed, "entry")
        _atom(entry, "id", f"urn:mekongpulse:cap:{run.cap_identifier}")
        _atom(entry, "title", f"{run.current_tier.label_en} — {place} ({run.commune_code})")
        _atom(entry, "updated", _rfc3339(_run_time(run)))
        if run.published_at is not None:
            _atom(entry, "published", _rfc3339(run.published_at))
        _atom(entry, "summary", _atom_summary(run))
        _atom(
            entry,
            "link",
            attrs={
                "rel": "alternate",
                "type": "application/cap+xml",
                "href": f"{base}/api/v1/cap/{run.cap_identifier}.xml",
            },
        )

    return ET.tostring(feed, encoding="UTF-8", xml_declaration=True).decode("utf-8")
