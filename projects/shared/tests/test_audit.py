"""Hash-chained approval audit tests."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from mekong_shared.audit import (
    GENESIS_HASH,
    ApprovalAuditRecord,
    build_approval_audit,
    canonical_sha256,
    compute_evidence_hash,
    verify_audit_chain,
)
from mekong_shared.models import CommuneRisk, RiskTier

T0 = datetime(2026, 10, 16, 5, 0, tzinfo=UTC)


def _risk(score: int = 95) -> CommuneRisk:
    return CommuneRisk(
        commune_code="081001",
        commune_name_kh="ខ្ពប",
        commune_name_en="Khpob",
        tier=RiskTier.DANGER,
        score=score,
        updated_at=T0,
    )


def _chain(n: int = 3) -> list[ApprovalAuditRecord]:
    records: list[ApprovalAuditRecord] = []
    prev = GENESIS_HASH
    for i in range(n):
        rec = build_approval_audit(
            run_id=f"run{i}",
            commune_code="081001",
            tier=RiskTier.DANGER,
            approved_by="officer_sok",
            approved_at=T0 + timedelta(minutes=i),
            draft_khmer=f"សារព្រមាន {i}",
            evidence_hash=compute_evidence_hash("081001", _risk()),
            prev_hash=prev,
            cap_xml="<alert/>" if i % 2 == 0 else None,
        )
        records.append(rec)
        prev = rec.record_hash
    return records


def test_canonical_sha256_is_order_independent_and_unicode():
    a = canonical_sha256({"b": 1, "a": "ខ្ពប"})
    b = canonical_sha256({"a": "ខ្ពប", "b": 1})
    assert a == b
    expected = hashlib.sha256('{"a":"ខ្ពប","b":1}'.encode()).hexdigest()
    assert a == expected


def test_canonical_sha256_handles_models_and_datetimes():
    assert canonical_sha256(_risk()) == canonical_sha256(
        _risk().model_dump(mode="json")
    )
    assert canonical_sha256({"t": T0}) == canonical_sha256(
        {"t": T0.isoformat().replace("+00:00", "Z")}
    )


def test_evidence_hash_is_deterministic_and_sensitive():
    h1 = compute_evidence_hash("081001", _risk(), tool_calls=[{"tool": "gauge"}])
    h2 = compute_evidence_hash("081001", _risk(), tool_calls=[{"tool": "gauge"}])
    assert h1 == h2
    assert h1 != compute_evidence_hash(
        "081001", _risk(score=70), tool_calls=[{"tool": "gauge"}]
    )
    assert h1 != compute_evidence_hash(
        "081001",
        _risk(),
        tool_calls=[{"tool": "gauge"}],
        satellite_opinion={"water": True},
    )


def test_build_record_fields():
    rec = _chain(1)[0]
    assert rec.prev_hash == GENESIS_HASH
    assert rec.tier == "DANGER"
    assert rec.draft_khmer_hash == hashlib.sha256("សារព្រមាន 0".encode()).hexdigest()
    assert rec.cap_hash == hashlib.sha256(b"<alert/>").hexdigest()
    assert len(rec.record_hash) == 64


def test_build_is_deterministic():
    assert _chain(2) == _chain(2)


def test_valid_chain_verifies():
    assert verify_audit_chain(_chain(4)) == (True, [])
    assert verify_audit_chain([]) == (True, [])


def test_tampered_field_detected():
    records = _chain(3)
    records[1] = records[1].model_copy(update={"approved_by": "mallory"})
    ok, errors = verify_audit_chain(records)
    assert not ok
    assert any("record 1" in e and "tampered" in e for e in errors)


def test_tampered_record_hash_breaks_next_link():
    records = _chain(3)
    forged = build_approval_audit(
        run_id="run1",
        commune_code="081001",
        tier="DANGER",
        approved_by="mallory",
        approved_at=records[1].approved_at,
        draft_khmer="forged",
        evidence_hash=records[1].evidence_hash,
        prev_hash=records[1].prev_hash,
    )
    records[1] = forged  # self-consistent, but record 2 still links to the original
    ok, errors = verify_audit_chain(records)
    assert not ok
    assert any("record 2" in e and "prev_hash" in e for e in errors)


def test_deleted_and_reordered_records_detected():
    records = _chain(3)
    assert not verify_audit_chain([records[0], records[2]])[0]
    assert not verify_audit_chain([records[1], records[0], records[2]])[0]
    assert not verify_audit_chain(records[1:])[0]  # first record must link to genesis


def test_timezone_representation_does_not_change_hash():
    rec = _chain(1)[0]
    shifted = rec.model_copy(
        update={"approved_at": rec.approved_at.astimezone(timezone(timedelta(hours=7)))}
    )
    assert verify_audit_chain([shifted]) == (True, [])


def test_json_round_trip_still_verifies():
    records = [
        ApprovalAuditRecord.model_validate_json(r.model_dump_json()) for r in _chain(3)
    ]
    assert verify_audit_chain(records) == (True, [])


def test_rejects_malformed_hash():
    with pytest.raises(ValidationError):
        build_approval_audit(
            run_id="r",
            commune_code="081001",
            tier="DANGER",
            approved_by="x",
            approved_at=T0,
            draft_khmer="x",
            evidence_hash="not-a-hash",
        )


def _legacy_record_hash(rec: ApprovalAuditRecord) -> str:
    """Hash exactly as computed before the `exercise` field existed."""
    payload = rec.model_dump(exclude={"record_hash", "exercise"})
    return canonical_sha256(payload)


def test_exercise_false_keeps_legacy_record_hash():
    """Existing production (Actual) audit records must keep their exact SHA-256."""
    for rec in _chain(3):
        assert rec.exercise is False
        assert rec.record_hash == _legacy_record_hash(rec)
    # A stored legacy record (no `exercise` key at all) still verifies.
    legacy = [ApprovalAuditRecord(**r.model_dump(exclude={"exercise"})) for r in _chain(3)]
    assert verify_audit_chain(legacy) == (True, [])


def test_exercise_true_is_hashed_and_tamper_evident():
    base = dict(
        run_id="ex1",
        commune_code="080404",
        tier=RiskTier.WARNING,
        approved_by="officer_sok",
        approved_at=T0,
        draft_khmer="សមយុទ្ធ",
        evidence_hash=compute_evidence_hash("080404", _risk()),
    )
    actual = build_approval_audit(**base)
    exercise = build_approval_audit(**base, exercise=True)
    assert exercise.exercise is True
    assert exercise.record_hash != actual.record_hash
    assert verify_audit_chain([exercise]) == (True, [])
    # Relabeling an exercise approval as a real one breaks the chain.
    relabeled = exercise.model_copy(update={"exercise": False})
    valid, errors = verify_audit_chain([relabeled])
    assert valid is False and "tampered" in errors[0]
