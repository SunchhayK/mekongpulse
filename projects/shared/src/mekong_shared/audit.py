"""SHA-256 hash-chained approval audit records.

Every human approval of an alert produces one record that binds the evidence
the officer saw, the exact Khmer draft, and the CAP XML (if any) to the
previous record's hash. Altering, removing, or reordering any record breaks
`verify_audit_chain`. Pure functions: no I/O.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from pydantic_core import to_jsonable_python

GENESIS_HASH = "0" * 64
_HEX64 = r"^[0-9a-f]{64}$"


class ApprovalAuditRecord(BaseModel):
    run_id: str
    commune_code: str
    tier: str
    approved_by: str
    approved_at: datetime
    prev_hash: str = Field(pattern=_HEX64)
    evidence_hash: str = Field(pattern=_HEX64)
    cap_hash: str | None = Field(default=None, pattern=_HEX64)
    draft_khmer_hash: str = Field(pattern=_HEX64)
    record_hash: str = Field(pattern=_HEX64)
    exercise: bool = False


def canonical_sha256(payload: Any) -> str:
    """SHA-256 of canonical JSON (sorted keys, compact, UTF-8, no ASCII escaping).

    Pydantic models, datetimes, dates, and enums serialize via pydantic's JSON
    encoder so equal data always hashes equally.
    """
    text = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=to_jsonable_python,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utc(value: datetime) -> datetime:
    """Normalize to UTC so a DB round-trip that changes the offset keeps the hash."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def compute_evidence_hash(
    commune_code: str,
    risk: Any,
    *,
    station: Any = None,
    tool_calls: list[dict] | None = None,
    satellite_opinion: Any = None,
) -> str:
    """Hash the evidence bundle shown to the approving officer."""
    return canonical_sha256(
        {
            "commune_code": commune_code,
            "risk": risk,
            "station": station,
            "tool_calls": tool_calls or [],
            "satellite_opinion": satellite_opinion,
        }
    )


def _record_hash(fields: dict[str, Any]) -> str:
    # `exercise` is hashed only when True so pre-existing (Actual) records keep their hashes.
    payload = {k: v for k, v in fields.items() if k not in ("record_hash", "exercise")}
    if fields.get("exercise") is True:
        payload["exercise"] = True
    payload["approved_at"] = _utc(payload["approved_at"])
    return canonical_sha256(payload)


def build_approval_audit(
    *,
    run_id: str,
    commune_code: str,
    tier: str,
    approved_by: str,
    approved_at: datetime,
    draft_khmer: str,
    evidence_hash: str,
    prev_hash: str = GENESIS_HASH,
    cap_xml: str | None = None,
    exercise: bool = False,
) -> ApprovalAuditRecord:
    """Create the next audit record, chained to `prev_hash`."""
    fields: dict[str, Any] = {
        "run_id": run_id,
        "commune_code": commune_code,
        "tier": str(tier),
        "approved_by": approved_by,
        "approved_at": approved_at,
        "prev_hash": prev_hash,
        "evidence_hash": evidence_hash,
        "cap_hash": _sha256_text(cap_xml) if cap_xml is not None else None,
        "draft_khmer_hash": _sha256_text(draft_khmer),
        "exercise": exercise,
    }
    return ApprovalAuditRecord(**fields, record_hash=_record_hash(fields))


def verify_audit_chain(
    records: Sequence[ApprovalAuditRecord],
) -> tuple[bool, list[str]]:
    """Recompute every record hash and check the prev_hash links."""
    errors: list[str] = []
    expected_prev = GENESIS_HASH
    for i, record in enumerate(records):
        if record.prev_hash != expected_prev:
            errors.append(
                f"record {i} ({record.run_id}): prev_hash {record.prev_hash[:12]}… "
                f"does not link to {expected_prev[:12]}…"
            )
        recomputed = _record_hash(record.model_dump())
        if recomputed != record.record_hash:
            errors.append(
                f"record {i} ({record.run_id}): record_hash mismatch (tampered)"
            )
        expected_prev = record.record_hash
    return not errors, errors
