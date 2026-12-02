"""risk_map() omits the heavy daily_outlook payload unless include_outlook=True."""

from __future__ import annotations

from datetime import date, datetime, timezone

from mekong_shared.memory_repo import MemoryRepository
from mekong_shared.models import Commune, CommuneRisk, DailyForecastPoint, FloodReason, RiskTier
from mekong_shared.postgres_repo import PostgresRepository

from test_firestore_repo import _make_repo

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)


def _risk() -> CommuneRisk:
    return CommuneRisk(
        commune_code="080404",
        commune_name_kh="កោះធំ ក",
        commune_name_en="Kaoh Thum Ka",
        province="Kandal",
        lat=11.21,
        lng=105.05,
        tier=RiskTier.WARNING,
        score=72,
        reason=FloodReason.RIVER_PULSE,
        confidence_score=84,
        forecast_sources=["glofas_v4"],
        daily_outlook=[
            DailyForecastPoint(
                forecast_date=date(2026, 12, 3),
                lead_day=1,
                tier=RiskTier.WARNING,
                projected_level_m=15.6,
            )
        ],
        updated_at=NOW,
    )


async def test_memory_risk_map_omits_outlook_without_mutating_store():
    repo = MemoryRepository()
    await repo.save_commune_risks([_risk()])

    slim = await repo.risk_map()
    assert slim[0].daily_outlook == []
    assert slim[0].confidence_score == 84
    assert slim[0].forecast_sources == ["glofas_v4"]

    full = await repo.risk_map(include_outlook=True)
    assert full[0].daily_outlook[0].projected_level_m == 15.6
    single = await repo.get_commune_risk("080404")
    assert single is not None and len(single.daily_outlook) == 1


async def test_firestore_risk_map_omits_outlook_by_default():
    repo, _ = _make_repo()
    await repo.seed_communes(
        [
            Commune(
                code="080404",
                name_kh="កោះធំ ក",
                name_en="Kaoh Thum Ka",
                province_en="Kandal",
                lat=11.21,
                lng=105.05,
            )
        ]
    )
    await repo.save_commune_risks([_risk()])

    slim = await repo.risk_map()
    assert slim[0].daily_outlook == []
    assert slim[0].confidence_score == 84

    full = await repo.risk_map(include_outlook=True)
    assert full[0].daily_outlook[0].lead_day == 1
    single = await repo.get_commune_risk("080404")
    assert single is not None and single.daily_outlook[0].projected_level_m == 15.6


async def test_firestore_risk_map_cache_hits_and_invalidates_on_save():
    repo, client = _make_repo()
    repo._risk_map_cache_ttl = 30.0
    await repo.seed_communes(
        [
            Commune(
                code="080404",
                name_kh="កោះធំ ក",
                name_en="Kaoh Thum Ka",
                province_en="Kandal",
                lat=11.21,
                lng=105.05,
            )
        ]
    )
    await repo.save_commune_risks([_risk()])

    first = await repo.risk_map()
    assert len(first) == 1 and first[0].tier is RiskTier.WARNING

    # Direct store edit is hidden while cache is warm; province filter reuses cache.
    client.store["communes/080404"]["current_risk_tier"] = RiskTier.DANGER.value
    cached = await repo.risk_map("Kandal")
    assert len(cached) == 1 and cached[0].tier is RiskTier.WARNING
    assert await repo.risk_map("Other") == []

    # Saving new risks invalidates the cache immediately.
    await repo.save_commune_risks([_risk().model_copy(update={"tier": RiskTier.DANGER, "score": 95})])
    refreshed = await repo.risk_map()
    assert refreshed[0].tier is RiskTier.DANGER and refreshed[0].score == 95


class _FakeConn:
    def __init__(self) -> None:
        self.queries: list[str] = []

    async def fetch(self, query: str, *args):
        self.queries.append(query)
        return []


class _Acquire:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _FakeConn:
        return self._conn

    async def __aexit__(self, *exc) -> bool:
        return False


class _FakePool:
    def __init__(self) -> None:
        self.conn = _FakeConn()

    def acquire(self) -> _Acquire:
        return _Acquire(self.conn)


async def test_postgres_risk_map_selects_outlook_only_when_requested():
    pg = PostgresRepository("postgresql://unused")
    pool = _FakePool()
    pg._pool = pool  # type: ignore[assignment]

    await pg.risk_map()
    default_sql = pool.conn.queries[-1]
    assert "daily_outlook" not in default_sql
    assert "c.*" not in default_sql
    assert "c.confidence_score" in default_sql
    assert "c.forecast_sources" in default_sql

    await pg.risk_map("Kandal", include_outlook=True)
    assert "c.daily_outlook" in pool.conn.queries[-1]
