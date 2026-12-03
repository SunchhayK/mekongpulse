"""F5: fork-proof atomic audit-chain publish across repository adapters."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from mekong_shared.audit import (
    GENESIS_HASH,
    ApprovalAuditRecord,
    build_approval_audit,
    verify_audit_chain,
)
from mekong_shared.memory_repo import MemoryRepository
from mekong_shared.models import AgentRun, AgentRunStatus, RiskTier

T0 = datetime(2026, 12, 2, 3, 0, tzinfo=UTC)


def _pending(run_id: str) -> AgentRun:
    return AgentRun(
        id=run_id,
        commune_code="080404",
        current_tier=RiskTier.WARNING,
        status=AgentRunStatus.PUBLISHING,
        draft_khmer=f"សេចក្តីប្រកាស {run_id}",
        created_at=T0,
        evidence_hash="e" * 64,
    )


def _finalizer(run: AgentRun, clock: list[int]):
    """Build the audited, published copy of `run` chained to `prev_hash`."""

    def finalize(prev_hash: str) -> AgentRun:
        clock[0] += 1
        approved_at = T0 + timedelta(seconds=clock[0])
        audit = build_approval_audit(
            run_id=run.id,
            commune_code=run.commune_code,
            tier=run.current_tier.value,
            approved_by="officer",
            approved_at=approved_at,
            draft_khmer=run.draft_khmer,
            evidence_hash=run.evidence_hash or GENESIS_HASH,
            prev_hash=prev_hash,
        )
        return run.model_copy(
            update={
                "status": AgentRunStatus.PUBLISHED,
                "approved_by": "officer",
                "approved_at": approved_at,
                "published_at": approved_at,
                "prev_audit_hash": prev_hash,
                "audit_hash": audit.record_hash,
            }
        )

    return finalize


def _records(runs: list[AgentRun]) -> list[ApprovalAuditRecord]:
    ordered = sorted(runs, key=lambda r: (r.approved_at, r.id))
    out = []
    for run in ordered:
        rebuilt = build_approval_audit(
            run_id=run.id,
            commune_code=run.commune_code,
            tier=run.current_tier.value,
            approved_by=run.approved_by or "",
            approved_at=run.approved_at,
            draft_khmer=run.draft_khmer,
            evidence_hash=run.evidence_hash or GENESIS_HASH,
            prev_hash=run.prev_audit_hash or GENESIS_HASH,
        )
        out.append(rebuilt.model_copy(update={"record_hash": run.audit_hash}))
    return out


async def test_memory_concurrent_publishes_form_one_linear_chain():
    repo = MemoryRepository()
    runs = [_pending(f"run-{i:02d}") for i in range(10)]
    for run in runs:
        await repo.add_agent_run(run)
    clock = [0]

    published = await asyncio.gather(
        *(repo.publish_agent_run_audited(run, _finalizer(run, clock)) for run in runs)
    )

    stored = [await repo.get_agent_run(r.id) for r in runs]
    assert all(r.status is AgentRunStatus.PUBLISHED for r in stored)
    assert {r.id for r in published} == {r.id for r in runs}
    # Zero forks: every prev hash is distinct and exactly one run starts at genesis.
    prevs = [r.prev_audit_hash for r in stored]
    assert len(set(prevs)) == 10
    assert prevs.count(GENESIS_HASH) == 1
    ok, errors = verify_audit_chain(_records(stored))
    assert (ok, errors) == (True, [])


async def test_memory_publish_chains_onto_existing_head_and_ignores_unpublished():
    repo = MemoryRepository()
    clock = [0]
    first = _pending("a")
    await repo.add_agent_run(first)
    head = await repo.publish_agent_run_audited(first, _finalizer(first, clock))
    assert head.prev_audit_hash == GENESIS_HASH

    # A rejected run with a stray hash must not become the chain head.
    stray = _pending("stray").model_copy(
        update={"status": AgentRunStatus.REJECTED, "audit_hash": "f" * 64, "approved_at": T0 + timedelta(hours=1)}
    )
    await repo.add_agent_run(stray)

    second = _pending("b")
    await repo.add_agent_run(second)
    nxt = await repo.publish_agent_run_audited(second, _finalizer(second, clock))
    assert nxt.prev_audit_hash == head.audit_hash
    assert verify_audit_chain(_records([head, nxt])) == (True, [])


async def test_firestore_publish_bootstraps_and_advances_audit_head():
    from test_firestore_repo import _make_repo

    repo, client = _make_repo()
    clock = [0]

    # A legacy published run (pre-head-doc) seeds the chain on first publish.
    legacy = _pending("legacy")
    legacy = _finalizer(legacy, clock)(GENESIS_HASH)
    await repo.add_agent_run(legacy)

    first = _pending("f1")
    await repo.add_agent_run(first)
    out1 = await repo.publish_agent_run_audited(first, _finalizer(first, clock))
    assert out1.prev_audit_hash == legacy.audit_hash
    head = client.store["_meta/audit_head"]
    assert head["last_hash"] == out1.audit_hash and head["last_run_id"] == "f1"
    assert head["updated_at"] == out1.approved_at.isoformat()

    second = _pending("f2")
    await repo.add_agent_run(second)
    out2 = await repo.publish_agent_run_audited(second, _finalizer(second, clock))
    assert out2.prev_audit_hash == out1.audit_hash
    assert client.store["_meta/audit_head"]["last_run_id"] == "f2"
    stored = [await repo.get_agent_run(i) for i in ("legacy", "f1", "f2")]
    assert verify_audit_chain(_records(stored)) == (True, [])


async def test_firestore_publish_on_empty_store_starts_at_genesis():
    from test_firestore_repo import _make_repo

    repo, _ = _make_repo()
    run = _pending("only")
    await repo.add_agent_run(run)
    out = await repo.publish_agent_run_audited(run, _finalizer(run, [0]))
    assert out.prev_audit_hash == GENESIS_HASH


class _FakeTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeConn:
    def __init__(self, head_hash: str | None) -> None:
        self.head_hash = head_hash
        self.executed: list[tuple[str, tuple]] = []

    def transaction(self):
        return _FakeTx()

    async def execute(self, sql: str, *args):
        self.executed.append((" ".join(sql.split()), args))

    async def fetchrow(self, sql: str, *args):
        self.executed.append((" ".join(sql.split()), args))
        return {"audit_hash": self.head_hash} if self.head_hash else None


class _FakeAcquire:
    def __init__(self, conn) -> None:
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *exc):
        return False


class _FakePool:
    def __init__(self, conn) -> None:
        self.conn = conn

    def acquire(self):
        return _FakeAcquire(self.conn)


async def test_postgres_publish_takes_advisory_lock_then_reads_head_and_updates():
    from mekong_shared.postgres_repo import PostgresRepository

    for head_hash, expected_prev in (("a" * 64, "a" * 64), (None, GENESIS_HASH)):
        conn = _FakeConn(head_hash)
        repo = PostgresRepository("postgresql://unused")
        repo._pool = _FakePool(conn)  # type: ignore[attr-defined]
        run = _pending("pg").model_copy(update={"audio_uri": "gs://b/x.mp3"})
        seen: list[str] = []

        def finalize(prev: str, run=run, seen=seen) -> AgentRun:
            seen.append(prev)
            return run.model_copy(update={"status": AgentRunStatus.PUBLISHED, "audit_hash": "c" * 64})

        out = await repo.publish_agent_run_audited(run, finalize)
        assert seen == [expected_prev] and out.audit_hash == "c" * 64
        sqls = [sql for sql, _ in conn.executed]
        assert sqls[0].startswith("SELECT pg_advisory_xact_lock(")
        assert conn.executed[0][1] == (782910341,)
        assert "ORDER BY COALESCE(approved_at, published_at, created_at) DESC, id DESC" in sqls[1]
        assert sqls[2].startswith("UPDATE agent_runs SET") and "audio_uri=$21" in sqls[2]
        assert "gs://b/x.mp3" in conn.executed[2][1]


# ---- N9/N11: targeted audio stamp + CAP identifier lookup -------------------


def _published(run_id: str, cap_identifier: str | None = None, cap_xml: str | None = "<alert/>"):
    return _pending(run_id).model_copy(
        update={
            "status": AgentRunStatus.PUBLISHED,
            "cap_identifier": cap_identifier,
            "cap_xml": cap_xml,
            "draft_english": "kept",
        }
    )


async def _check_audio_and_cap_lookup(repo) -> None:
    sent = T0 + timedelta(minutes=5)
    await repo.add_agent_run(_published("pub", "mekongpulse-080404-WARNING-pub"))
    await repo.add_agent_run(_published("nocap", "cap-nocap", cap_xml=None))
    await repo.add_agent_run(_pending("pend").model_copy(update={"cap_identifier": "cap-pend", "cap_xml": "<a/>"}))

    await repo.mark_agent_run_audio_sent("pub", sent)
    stamped = await repo.get_agent_run("pub")
    assert stamped.audio_sent_at == sent
    assert stamped.draft_english == "kept" and stamped.cap_xml == "<alert/>"

    by_cap = await repo.get_agent_run_by_cap_identifier("mekongpulse-080404-WARNING-pub")
    assert by_cap is not None and by_cap.id == "pub"
    by_id = await repo.get_agent_run_by_cap_identifier("pub")
    assert by_id is not None and by_id.id == "pub"
    assert await repo.get_agent_run_by_cap_identifier("cap-nocap") is None
    assert await repo.get_agent_run_by_cap_identifier("nocap") is None
    assert await repo.get_agent_run_by_cap_identifier("cap-pend") is None
    assert await repo.get_agent_run_by_cap_identifier("pend") is None
    assert await repo.get_agent_run_by_cap_identifier("missing") is None


async def test_memory_audio_stamp_and_cap_lookup():
    await _check_audio_and_cap_lookup(MemoryRepository())


async def test_firestore_audio_stamp_and_cap_lookup():
    from test_firestore_repo import _make_repo

    repo, client = _make_repo()
    await _check_audio_and_cap_lookup(repo)
    # Stamp is a field-level merge, never a whole-document rewrite.
    assert client.store["agent_runs/pub"]["audio_sent_at"] == (T0 + timedelta(minutes=5)).isoformat()
    assert client.store["agent_runs/pub"]["draft_english"] == "kept"


async def test_firestore_audio_stamp_prefers_document_update():
    from test_firestore_repo import _FakeDocRef, _make_repo

    repo, _ = _make_repo()
    calls: list[dict] = []

    def update(self, payload):
        calls.append(payload)
        self.set(payload, merge=True)

    _FakeDocRef.update = update  # type: ignore[attr-defined]
    try:
        await repo.add_agent_run(_published("pub"))
        await repo.mark_agent_run_audio_sent("pub", T0)
    finally:
        del _FakeDocRef.update  # type: ignore[attr-defined]
    assert calls == [{"audio_sent_at": T0.isoformat()}]


async def test_postgres_audio_stamp_and_cap_lookup_sql():
    from mekong_shared.postgres_repo import SCHEMA_SQL, PostgresRepository

    conn = _FakeConn(None)
    repo = PostgresRepository("postgresql://unused")
    repo._pool = _FakePool(conn)  # type: ignore[attr-defined]

    await repo.mark_agent_run_audio_sent("r1", T0)
    sql, args = conn.executed[0]
    assert sql == "UPDATE agent_runs SET audio_sent_at=$2 WHERE id=$1" and args == ("r1", T0)

    assert await repo.get_agent_run_by_cap_identifier("cap-1") is None
    sql, args = conn.executed[1]
    assert sql.startswith("SELECT * FROM agent_runs WHERE status = $2 AND cap_xml IS NOT NULL")
    assert "(cap_identifier = $1 OR id = $1) LIMIT 1" in sql
    assert args == ("cap-1", AgentRunStatus.PUBLISHED.value)
    assert (
        "CREATE INDEX IF NOT EXISTS idx_agent_runs_cap_identifier ON agent_runs(cap_identifier);"
        in SCHEMA_SQL
    )


# ---- T-Exercise: `exercise` round-trips without a breaking migration ----------


def test_agent_run_exercise_defaults_false_for_old_documents():
    legacy_doc = _pending("old").model_dump(mode="json", exclude={"exercise"})
    assert "exercise" not in legacy_doc
    assert AgentRun.model_validate(legacy_doc).exercise is False
    doc = _pending("ex").model_copy(update={"exercise": True}).model_dump(mode="json")
    assert AgentRun.model_validate(doc).exercise is True


async def test_memory_exercise_round_trip():
    repo = MemoryRepository()
    await repo.add_agent_run(_pending("ex").model_copy(update={"exercise": True}))
    await repo.add_agent_run(_pending("pub"))
    assert (await repo.get_agent_run("ex")).exercise is True
    assert (await repo.get_agent_run("pub")).exercise is False


async def test_postgres_exercise_column_is_additive_and_round_trips():
    from mekong_shared.postgres_repo import SCHEMA_SQL, PostgresRepository, _agent_run_from_row

    assert (
        "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS exercise boolean NOT NULL DEFAULT false;"
        in SCHEMA_SQL
    )
    conn = _FakeConn(None)
    repo = PostgresRepository("postgresql://unused")
    repo._pool = _FakePool(conn)  # type: ignore[attr-defined]
    run = _pending("ex").model_copy(update={"exercise": True})
    await repo.add_agent_run(run)
    await repo.update_agent_run(run)
    insert_sql, insert_args = conn.executed[0]
    update_sql, update_args = conn.executed[1]
    assert "audio_sent_at, exercise)" in insert_sql and insert_args[-1] is True
    assert "exercise=$23" in update_sql and update_args[-1] is True

    row = {
        **_pending("old").model_dump(exclude={"exercise", "tool_calls"}),
        "tool_calls": "[]",
        "current_tier": "WARNING",
        "status": AgentRunStatus.PUBLISHED.value,
        "previous_tier": None,
    }
    assert _agent_run_from_row(row).exercise is False  # pre-migration row
    assert _agent_run_from_row({**row, "exercise": True}).exercise is True
