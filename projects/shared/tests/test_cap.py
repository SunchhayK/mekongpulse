"""CAP 1.2 generator + validator tests."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta, timezone

import pytest

from mekong_shared.agronomy import AgriDecisionEngine
from mekong_shared.cap import CAP_NAMESPACE, build_cap_alert_xml, validate_cap_xml
from mekong_shared.models import Commune, CommuneRisk, CropStage, FloodReason, RiskTier

NS = {"cap": CAP_NAMESPACE}
SENT = datetime(2026, 10, 16, 5, 30, 15, 123456, tzinfo=UTC)


def _commune(**kw) -> Commune:
    base = {
        "code": "081001",
        "name_kh": "ខ្ពប",
        "name_en": "Khpob",
        "district_kh": "ស្អាង",
        "district_en": "S'ang",
        "province_code": "08",
        "province_kh": "កណ្ដាល",
        "province_en": "Kandal",
        "lat": 11.266,
        "lng": 105.033,
        "nearest_station_id": "033402",
    }
    base.update(kw)
    return Commune(**base)


def _risk(
    tier: RiskTier = RiskTier.DANGER, lead: int | None = 0, estimated: bool = False
) -> CommuneRisk:
    return CommuneRisk(
        commune_code="081001",
        commune_name_kh="ខ្ពប",
        commune_name_en="Khpob",
        province="Kandal",
        tier=tier,
        score=95,
        reason=FloodReason.RIVER_OVERFLOW,
        lead_time_hours=lead,
        drivers=["level 8.50m >= flood stage 8.40m"],
        station_id="033402",
        estimated=estimated,
        updated_at=SENT,
    )


def _build(tier=RiskTier.DANGER, lead=0, **kw) -> str:
    risk = _risk(tier, lead, kw.pop("estimated", False))
    directives = AgriDecisionEngine().evaluate(
        tier, CropStage.RIPENING, lead_time_hours=lead
    )
    return build_cap_alert_xml(
        _commune(),
        risk,
        directives,
        kw.pop("khmer_text", "សូមប្រមូលផលស្រូវទុំជាបន្ទាន់"),
        sent_at=kw.pop("sent_at", SENT),
        **kw,
    )


def _root(xml: str) -> ET.Element:
    return ET.fromstring(xml.encode("utf-8"))


def test_generated_alert_is_valid_and_bilingual():
    xml = _build(audio_url="https://example.test/a.mp3", approved_by="officer_sok")
    assert xml.startswith("<?xml")
    assert f'xmlns="{CAP_NAMESPACE}"' in xml
    result = validate_cap_xml(xml)
    assert result.valid, result.errors
    assert result.status == "Actual"
    assert result.info_languages == ["km-KH", "en-US"]
    assert result.identifier == "mekongpulse-081001-DANGER-20261016T123015"


def test_root_fields_and_cambodia_offset():
    root = _root(_build(approved_by="officer_sok"))
    assert root.findtext("cap:sent", namespaces=NS) == "2026-10-16T12:30:15+07:00"
    assert root.findtext("cap:scope", namespaces=NS) == "Public"
    assert root.findtext("cap:msgType", namespaces=NS) == "Alert"
    assert "officer_sok" in root.findtext("cap:note", namespaces=NS)
    info = root.find("cap:info", NS)
    assert info.findtext("cap:expires", namespaces=NS) == "2026-10-17T12:30:15+07:00"


def test_no_note_without_approver():
    assert _root(_build()).find("cap:note", NS) is None


def test_khmer_text_round_trips_utf8():
    root = _root(_build(khmer_text="ទឹកជំនន់ ប្រមូលផល"))
    km = root.findall("cap:info", NS)[0]
    assert km.findtext("cap:description", namespaces=NS) == "ទឹកជំនន់ ប្រមូលផល"
    assert "ប្រមូលផល" in km.findtext("cap:instruction", namespaces=NS)
    assert "ឃុំខ្ពប" in km.findtext("cap:headline", namespaces=NS)


@pytest.mark.parametrize(
    ("tier", "lead", "estimated", "expected"),
    [
        (RiskTier.DANGER, 0, False, ("Immediate", "Extreme", "Observed")),
        (RiskTier.DANGER, 12, False, ("Immediate", "Extreme", "Likely")),
        (RiskTier.DANGER, 0, True, ("Immediate", "Extreme", "Likely")),
        (RiskTier.WARNING, 24, False, ("Expected", "Severe", "Likely")),
        (RiskTier.ADVISORY, None, False, ("Future", "Moderate", "Possible")),
        (RiskTier.NORMAL, None, False, ("Past", "Minor", "Unlikely")),
    ],
)
def test_tier_mapping(tier, lead, estimated, expected):
    xml = _build(tier, lead, estimated=estimated)
    assert validate_cap_xml(xml).valid
    for info in _root(xml).findall("cap:info", NS):
        got = tuple(
            info.findtext(f"cap:{t}", namespaces=NS)
            for t in ("urgency", "severity", "certainty")
        )
        assert got == expected


def test_parameters_resource_and_area():
    root = _root(_build(audio_url="https://example.test/a.mp3"))
    for info in root.findall("cap:info", NS):
        params = {
            p.findtext("cap:valueName", namespaces=NS): p.findtext(
                "cap:value", namespaces=NS
            )
            for p in info.findall("cap:parameter", NS)
        }
        assert params == {
            "commune_code": "081001",
            "risk_tier": "DANGER",
            "risk_score": "95",
            "station_id": "033402",
            "lead_time_hours": "0",
        }
        res = info.find("cap:resource", NS)
        assert res.findtext("cap:mimeType", namespaces=NS) == "audio/mpeg"
        assert res.findtext("cap:uri", namespaces=NS) == "https://example.test/a.mp3"
        area = info.find("cap:area", NS)
        assert area.findtext("cap:circle", namespaces=NS) == "11.266,105.033 3.0"
        assert (
            area.findtext("cap:geocode/cap:valueName", namespaces=NS)
            == "MEF_COMMUNE_CODE"
        )
        assert area.findtext("cap:geocode/cap:value", namespaces=NS) == "081001"


def test_no_resource_without_audio():
    assert _root(_build()).find("cap:info/cap:resource", NS) is None


def test_closed_polygon_used_open_polygon_falls_back_to_circle():
    ring = [(11.2, 105.0), (11.3, 105.0), (11.3, 105.1), (11.2, 105.0)]
    area = _root(_build(boundary_polygon=ring)).find("cap:info/cap:area", NS)
    assert (
        area.findtext("cap:polygon", namespaces=NS)
        == "11.2,105.0 11.3,105.0 11.3,105.1 11.2,105.0"
    )
    assert area.find("cap:circle", NS) is None
    area = _root(_build(boundary_polygon=ring[:3])).find("cap:info/cap:area", NS)
    assert area.find("cap:polygon", NS) is None
    assert area.find("cap:circle", NS) is not None


@pytest.mark.parametrize("status", ["Actual", "Exercise", "Test"])
def test_supported_statuses(status):
    result = validate_cap_xml(_build(status=status))
    assert result.valid and result.status == status


def test_builder_rejects_bad_inputs():
    with pytest.raises(ValueError):
        _build(status="Draft")
    with pytest.raises(ValueError):
        _build(msg_type="Bogus")
    with pytest.raises(ValueError):
        _build(identifier="has space")


def test_naive_sent_at_treated_as_utc():
    root = _root(_build(sent_at=datetime(2026, 10, 16, 0, 0, 0)))  # noqa: DTZ001 - naive on purpose
    assert root.findtext("cap:sent", namespaces=NS) == "2026-10-16T07:00:00+07:00"


# ---- validator failure cases ------------------------------------------------


def _mutate(xml: str, fn) -> str:
    ET.register_namespace("", CAP_NAMESPACE)
    root = _root(xml)
    fn(root)
    return ET.tostring(root, encoding="unicode")


def test_validator_rejects_malformed_xml():
    result = validate_cap_xml("<alert><unclosed></alert>")
    assert not result.valid and "parse error" in result.errors[0]


def test_validator_rejects_wrong_namespace():
    result = validate_cap_xml('<alert xmlns="urn:oasis:names:tc:emergency:cap:1.1"/>')
    assert not result.valid and "root element" in result.errors[0]


def test_validator_rejects_missing_identifier():
    xml = _mutate(_build(), lambda r: r.remove(r.find("cap:identifier", NS)))
    result = validate_cap_xml(xml)
    assert not result.valid
    assert any("<identifier>" in e for e in result.errors)


@pytest.mark.parametrize(
    ("tag", "value"),
    [
        ("status", "Live"),
        ("msgType", "Notice"),
        ("scope", "Everyone"),
        ("sent", "2026-10-16T05:30:15Z"),
    ],
)
def test_validator_rejects_bad_root_enums(tag, value):
    def fn(r):
        r.find(f"cap:{tag}", NS).text = value

    result = validate_cap_xml(_mutate(_build(), fn))
    assert not result.valid
    assert any(f"<{tag}>" in e for e in result.errors)


def test_validator_rejects_bad_info_enum_and_missing_headline():
    def fn(r):
        info = r.find("cap:info", NS)
        info.find("cap:severity", NS).text = "Catastrophic"
        info.remove(info.find("cap:headline", NS))

    result = validate_cap_xml(_mutate(_build(), fn))
    assert not result.valid
    assert any("<severity>" in e for e in result.errors)
    assert any("<headline>" in e for e in result.errors)


def test_validator_requires_info_block():
    def fn(r):
        for info in r.findall("cap:info", NS):
            r.remove(info)

    result = validate_cap_xml(_mutate(_build(), fn))
    assert not result.valid
    assert any("<info>" in e for e in result.errors)


def test_validator_requires_area_location():
    def fn(r):
        area = r.find("cap:info/cap:area", NS)
        area.remove(area.find("cap:geocode", NS))
        area.remove(area.find("cap:circle", NS))

    result = validate_cap_xml(_mutate(_build(), fn))
    assert not result.valid
    assert any("geocode" in e for e in result.errors)


def test_validator_accepts_circle_only_area():
    def fn(r):
        for area in r.findall("cap:info/cap:area", NS):
            area.remove(area.find("cap:geocode", NS))

    assert validate_cap_xml(_mutate(_build(), fn)).valid


# ---- public CAP Atom feed ----------------------------------------------------

ATOM = {"a": "http://www.w3.org/2005/Atom"}


def _feed_run(run_id: str, approved_at: datetime, **kw):
    from mekong_shared.models import AgentRun, AgentRunStatus

    fields = {
        "id": run_id,
        "commune_code": "081001",
        "commune_name_en": "Prek Thmei",
        "current_tier": RiskTier.DANGER,
        "status": AgentRunStatus.PUBLISHED,
        "draft_khmer": "សេចក្តីប្រកាស",
        "draft_english": "Flood Danger for Prek Thmei. Move livestock to high ground.",
        "created_at": approved_at,
        "approved_at": approved_at,
        "published_at": approved_at,
        "cap_xml": "<alert/>",
        "cap_identifier": f"mekongpulse-081001-DANGER-{run_id}",
    }
    fields.update(kw)
    return AgentRun(**fields)


def test_atom_feed_lists_published_cap_runs_newest_first():
    from mekong_shared.cap import build_cap_atom_feed
    from mekong_shared.models import AgentRunStatus

    t0 = datetime(2026, 11, 30, 3, 0, tzinfo=UTC)
    runs = [
        _feed_run("r1", t0),
        _feed_run("r2", t0.replace(hour=5)),
        _feed_run("pending", t0, status=AgentRunStatus.PENDING_APPROVAL),
        _feed_run("nocap", t0, cap_xml=None),
        _feed_run("noid", t0, cap_identifier=None),
    ]
    xml = build_cap_atom_feed(runs, base_url="https://api.example.test/")
    root = ET.fromstring(xml.encode("utf-8"))

    assert root.tag == "{http://www.w3.org/2005/Atom}feed"
    assert xml.startswith("<?xml") and 'xmlns="http://www.w3.org/2005/Atom"' in xml
    assert root.findtext("a:id", namespaces=ATOM) == "https://api.example.test/api/v1/cap/feed.xml"
    assert root.findtext("a:updated", namespaces=ATOM) == "2026-11-30T05:00:00Z"
    assert root.findtext("a:author/a:name", namespaces=ATOM) == "MekongPulse"

    entries = root.findall("a:entry", namespaces=ATOM)
    assert [e.findtext("a:id", namespaces=ATOM) for e in entries] == [
        "urn:mekongpulse:cap:mekongpulse-081001-DANGER-r2",
        "urn:mekongpulse:cap:mekongpulse-081001-DANGER-r1",
    ]
    first = entries[0]
    assert first.findtext("a:updated", namespaces=ATOM) == "2026-11-30T05:00:00Z"
    assert "Prek Thmei" in first.findtext("a:title", namespaces=ATOM)
    assert first.findtext("a:summary", namespaces=ATOM).startswith("Flood Danger")
    link = first.find("a:link", namespaces=ATOM)
    assert link.get("rel") == "alternate"
    assert link.get("type") == "application/cap+xml"
    assert link.get("href") == (
        "https://api.example.test/api/v1/cap/mekongpulse-081001-DANGER-r2.xml"
    )


def test_atom_feed_html_alternate_uses_web_base_url():
    from mekong_shared.cap import build_cap_atom_feed

    def html_alternate(xml: str) -> str:
        root = ET.fromstring(xml.encode("utf-8"))
        return next(
            link.get("href")
            for link in root.findall("a:link", namespaces=ATOM)
            if link.get("rel") == "alternate" and link.get("type") == "text/html"
        )

    api = "https://api.example.test/"
    assert html_alternate(build_cap_atom_feed([], base_url=api)) == "https://api.example.test"
    xml = build_cap_atom_feed([], base_url=api, web_base_url="https://web.example.test/")
    assert html_alternate(xml) == "https://web.example.test"


def test_atom_feed_empty_is_valid_and_honours_overrides():
    from mekong_shared.cap import build_cap_atom_feed

    stamp = datetime(2026, 12, 1, 10, 30, tzinfo=timezone(timedelta(hours=7)))
    xml = build_cap_atom_feed(
        [], base_url="https://api.example.test", feed_url="https://x.test/feed", updated_at=stamp
    )
    root = ET.fromstring(xml.encode("utf-8"))
    assert root.tag == "{http://www.w3.org/2005/Atom}feed"
    assert root.findall("a:entry", namespaces=ATOM) == []
    assert root.findtext("a:id", namespaces=ATOM) == "https://x.test/feed"
    assert root.findtext("a:updated", namespaces=ATOM) == "2026-12-01T03:30:00Z"
    self_link = [
        link for link in root.findall("a:link", namespaces=ATOM) if link.get("rel") == "self"
    ]
    assert self_link[0].get("href") == "https://x.test/feed"
    for required in ("id", "title", "updated"):
        assert root.find(f"a:{required}", namespaces=ATOM) is not None


def test_atom_feed_escapes_and_truncates_summary():
    from mekong_shared.cap import build_cap_atom_feed

    t0 = datetime(2026, 11, 30, 3, 0, tzinfo=UTC)
    run = _feed_run("r1", t0, draft_english="<b>Danger</b> & rising " + "x" * 400)
    xml = build_cap_atom_feed([run], base_url="https://api.example.test")
    summary = ET.fromstring(xml.encode("utf-8")).find("a:entry/a:summary", namespaces=ATOM).text
    assert summary.startswith("<b>Danger</b> & rising") and summary.endswith("…")
    assert len(summary) <= 280
