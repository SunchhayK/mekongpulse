"""MekongSentinel autonomous patrol (FR-07, AC-03, BUG-03, IMP-06).

Runs on the 15-minute scheduler: syncs state, detects upward tier transitions,
enforces the 6-hour per-commune debounce (while always allowing strictly higher
severity escalations such as WARNING -> DANGER to bypass debounce), pre-warms
Khmer voice audio for communes entering WARNING/DANGER, and dispatches to
subscribers and the public channel (via the injected dispatcher). Every escalation
is logged to `sentinel_patrol_runs`/`sentinel_alerts`. When a commune drops back
below WARNING, subscribers who were warned get a one-off "all clear" message
(subscribers only, no channel post, not stored as an escalation alert).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Sequence

from .bulletin import format_bilingual_broadcast
from .cache import InMemoryStateStore, StateStore
from .config import Settings
from .logging_utils import log_event
from .models import (
    AssessmentResult,
    Commune,
    CropStage,
    CropType,
    PatrolRun,
    RiskTier,
    SentinelAlert,
    Subscription,
)
from .pipeline import Pipeline, RiskTransition

log = logging.getLogger("mekongpulse.sentinel")

PATROL_DISPATCH_CONCURRENCY = 5
MAX_PREWARM_COMMUNES = 15
PATROL_LOCK_KEY = "sentinel:patrol:lock"
PATROL_LOCK_TTL_SECONDS = 300.0


class DispatchResult(int):
    """Int-compatible dispatch outcome carrying per-chat delivery details.

    Subclasses `int` so callers expecting a delivered count (`== 2`, JSON
    serialization, arithmetic) remain backward-compatible while `SentinelPatrol`
    can inspect exact confirmed `delivered_chat_ids` before calling `touch_notified`.
    """

    delivered_chat_ids: tuple[str, ...]
    failed_chat_ids: tuple[str, ...]
    pruned_chat_ids: tuple[str, ...]

    def __new__(
        cls,
        delivered_chat_ids: Sequence[str | int] = (),
        *,
        failed_chat_ids: Sequence[str | int] = (),
        pruned_chat_ids: Sequence[str | int] = (),
    ) -> "DispatchResult":
        delivered = tuple(str(cid) for cid in delivered_chat_ids)
        obj = super().__new__(cls, len(delivered))
        obj.delivered_chat_ids = delivered
        obj.failed_chat_ids = tuple(str(cid) for cid in failed_chat_ids)
        obj.pruned_chat_ids = tuple(str(cid) for cid in pruned_chat_ids)
        return obj


Dispatcher = Callable[[SentinelAlert, list[Subscription], bool], Awaitable[int | DispatchResult]]


def _delivered_chat_ids(
    dispatch_result: int | DispatchResult, group: list[Subscription]
) -> set[str]:
    if isinstance(dispatch_result, DispatchResult):
        return set(dispatch_result.delivered_chat_ids)
    delivered = int(dispatch_result)
    if delivered >= len(group):
        return {sub.telegram_chat_id for sub in group}
    if delivered <= 0:
        return set()
    return {sub.telegram_chat_id for sub in group[:delivered]}


def all_clear_text(commune: Commune, tier: RiskTier) -> str:
    """Bilingual de-escalation notice (Khmer first) for previously warned subscribers."""
    khmer = (
        f"✅ **ស្ថានភាពប្រសើរឡើង · ឃុំ{commune.name_kh}**\n"
        f"ហានិភ័យទឹកជំនន់បានធ្លាក់ចុះមកកម្រិត{tier.label_kh}វិញ។ "
        "សូមបន្តតាមដានទន្លេ។ យើងនឹងជូនដំណឹងម្តងទៀត ប្រសិនបើទឹកឡើងវិញ។"
    )
    english = (
        f"✅ **All clear · {commune.name_en} Commune**\n"
        f"The flood risk has dropped back to {tier.value.title()}. "
        "Keep watching the river; we will alert you again if the water rises."
    )
    return format_bilingual_broadcast(khmer, english)


async def _noop_dispatcher(
    alert: SentinelAlert, subscribers: list[Subscription], post_to_channel: bool = True
) -> int:
    """Records without delivering (offline/dev); returns delivered count."""
    return 0


@dataclass
class PatrolSummary:
    run: PatrolRun | None
    alerts: list[SentinelAlert]
    debounced: list[str]
    transitions: list[RiskTransition] = field(default_factory=list)
    skipped: bool = False
    skip_reason: str | None = None


class SentinelPatrol:
    def __init__(
        self,
        pipeline: Pipeline,
        *,
        settings: Settings | None = None,
        dispatcher: Dispatcher | None = None,
        escalate_from: RiskTier = RiskTier.WARNING,
        state_store: StateStore | None = None,
        lock_key: str = PATROL_LOCK_KEY,
        lock_ttl_seconds: float = PATROL_LOCK_TTL_SECONDS,
    ) -> None:
        self._pipeline = pipeline
        self._settings = settings or pipeline.settings
        self._dispatcher = dispatcher or _noop_dispatcher
        self._escalate_from = escalate_from
        self._state_store = (
            state_store
            if state_store is not None
            else (pipeline.state_store if pipeline.state_store is not None else InMemoryStateStore())
        )
        self._lock_key = lock_key
        self._lock_ttl_seconds = max(1.0, float(lock_ttl_seconds))

    async def _acquire_patrol_lock(self, token: str) -> bool:
        store = self._state_store
        if hasattr(store, "acquire_lock"):
            return bool(await store.acquire_lock(self._lock_key, token, self._lock_ttl_seconds))
        existing = await store.get_json(self._lock_key)
        if existing is not None:
            return False
        await store.set_json(self._lock_key, token, ttl_seconds=self._lock_ttl_seconds)
        return True

    async def _release_patrol_lock(self, token: str) -> None:
        store = self._state_store
        try:
            if hasattr(store, "release_lock"):
                await store.release_lock(self._lock_key, token)
            else:
                current = await store.get_json(self._lock_key)
                if current == token:
                    await store.delete(self._lock_key)
        except Exception as exc:  # noqa: BLE001 - lock release must not mask patrol result
            log_event(log, "SENTINEL_LOCK_RELEASE_FAILED", error=str(exc))

    async def _presynthesize_commune_audio(self, commune_code: str) -> None:
        """Pre-warm default RIPENING Khmer MP3 audio for instant /commune playback (IMP-06)."""
        try:
            await self._pipeline.assess_commune(
                commune_code, CropStage.RIPENING, with_audio=True
            )
        except Exception as exc:  # noqa: BLE001 - pre-warming must never break patrol
            log_event(
                log,
                "SENTINEL_AUDIO_PREWARM_FAILED",
                commune_code=commune_code,
                error=str(exc),
            )

    async def run(self) -> PatrolSummary:
        lock_token = uuid.uuid4().hex
        if not await self._acquire_patrol_lock(lock_token):
            log_event(log, "SENTINEL_PATROL_SKIPPED", reason="already_running")
            return PatrolSummary(
                run=None,
                alerts=[],
                debounced=[],
                transitions=[],
                skipped=True,
                skip_reason="already_running",
            )

        try:
            return await self._run_locked()
        finally:
            await self._release_patrol_lock(lock_token)

    async def _run_locked(self) -> PatrolSummary:
        started = time.monotonic()
        summary, transitions = await self._pipeline.sync()

        pending: list[tuple[SentinelAlert, AssessmentResult]] = []
        debounced: list[str] = []
        eligible: list[RiskTransition] = []
        now = datetime.now(timezone.utc)
        debounce = timedelta(hours=self._settings.sentinel_debounce_hours)

        # Persist PatrolRun before dispatch so every SentinelAlert carries a real patrol_run_id
        # for idempotent Cloud Tasks dedup keys and foreign-key integrity.
        run = await self._pipeline.repo.save_patrol_run(
            PatrolRun(
                run_at=now,
                stations_polled=summary.stations_polled,
                communes_evaluated=summary.communes_evaluated,
                alerts_dispatched_count=0,
                execution_duration_ms=0,
            )
        )

        all_clear: list[RiskTransition] = []
        for transition in transitions:
            current = transition.current.tier
            previous = transition.previous or RiskTier.NORMAL
            if current.severity <= previous.severity:  # only escalations
                if previous.severity >= self._escalate_from.severity > current.severity:
                    last = await self._pipeline.repo.last_sentinel_alert(transition.commune.code)
                    # Inside the debounce window a re-rise to the same tier would be
                    # suppressed, so an all clear then could leave farmers unwarned.
                    if last is None or now - last.dispatched_at.astimezone(timezone.utc) >= debounce:
                        all_clear.append(transition)
                continue
            if current.severity < self._escalate_from.severity:
                continue

            commune_code = transition.commune.code
            last = await self._pipeline.repo.last_sentinel_alert(commune_code)
            if last is not None:
                elapsed = now - last.dispatched_at.astimezone(timezone.utc)
                # BUG-03: only suppress alerts at the same or lower severity;
                # escalations to a strictly higher tier (WARNING -> DANGER) bypass debounce.
                if elapsed < debounce and current.severity <= last.risk_tier.severity:
                    debounced.append(commune_code)
                    continue

            eligible.append(transition)

        dispatch_sem = asyncio.Semaphore(PATROL_DISPATCH_CONCURRENCY)

        async def _dispatch_transition(
            transition: RiskTransition,
        ) -> tuple[list[tuple[SentinelAlert, AssessmentResult]], tuple[int, float, str] | None]:
            commune_code = transition.commune.code
            local_pending: list[tuple[SentinelAlert, AssessmentResult]] = []
            async with dispatch_sem:
                subscribers = await self._pipeline.repo.subscriptions_for_commune(commune_code)
                by_profile: dict[tuple[CropType, CropStage | None], list[Subscription]] = {}
                for sub in subscribers:
                    if sub.crop_type is CropType.RICE:
                        effective_stage: CropStage | None = (
                            sub.crop_stage or CropStage.RIPENING  # INV-03 protective default
                        )
                    else:
                        effective_stage = None
                    by_profile.setdefault((sub.crop_type, effective_stage), []).append(sub)

                plan: list[tuple[CropType, CropStage | None, list[Subscription]]] = []
                for stage in (
                    CropStage.RIPENING,
                    CropStage.TILLERING,
                    CropStage.VEGETATIVE,
                    CropStage.FLOWERING,
                ):
                    group = by_profile.get((CropType.RICE, stage))
                    if group is not None:
                        plan.append((CropType.RICE, stage, group))
                for crop_type in (CropType.VEGETABLES, CropType.LIVESTOCK):
                    group = by_profile.get((crop_type, None))
                    if group is not None:
                        plan.append((crop_type, None, group))
                if not plan or plan[0][:2] != (CropType.RICE, CropStage.RIPENING):
                    # No ripening rice subscribers: still post the conservative version publicly.
                    plan.insert(0, (CropType.RICE, CropStage.RIPENING, []))

                ripening_synthesized = False
                for index, (crop_type, crop_stage, group) in enumerate(plan):
                    assess_stage = crop_stage or CropStage.RIPENING
                    want_audio = bool(group)
                    assessment = await self._pipeline.assess_commune(
                        commune_code,
                        assess_stage,
                        with_audio=want_audio,
                        crop_type=crop_type,
                    )
                    if (
                        crop_type is CropType.RICE
                        and assess_stage is CropStage.RIPENING
                        and want_audio
                        and assessment.audio is not None
                    ):
                        ripening_synthesized = True
                    alert = SentinelAlert(
                        patrol_run_id=run.id,
                        commune_id=commune_code,
                        station_id=transition.current.station_id,
                        risk_tier=assessment.risk_tier,
                        lead_time_hours=assessment.lead_time_hours,
                        crop_type=crop_type,
                        crop_stage=crop_stage,
                        directive_title=(
                            assessment.directives[0].title_en if assessment.directives else ""
                        ),
                        bulletin_text=assessment.khmer_bulletin,
                        english_bulletin=assessment.english_bulletin,
                        audio_url=assessment.audio.url if assessment.audio else None,
                        dispatched_at=datetime.now(timezone.utc),
                        recipients_count=0,
                    )
                    dispatch_result = await self._dispatcher(alert, group, index == 0)
                    delivered = int(dispatch_result)
                    delivered_ids = _delivered_chat_ids(dispatch_result, group)

                    alert = alert.model_copy(update={"recipients_count": delivered})
                    for sub in group:
                        if sub.telegram_chat_id in delivered_ids:
                            await self._pipeline.repo.touch_notified(
                                sub.telegram_chat_id, commune_code, assessment.risk_tier, now
                            )
                    local_pending.append((alert, assessment))
                    log_event(
                        log,
                        "SENTINEL_ALERT_DISPATCHED",
                        commune_code=commune_code,
                        risk_tier=assessment.risk_tier.value,
                        crop_type=crop_type.value,
                        crop_stage=crop_stage.value if crop_stage is not None else None,
                        recipients=delivered,
                        audio=bool(assessment.audio),
                    )

                prewarm_candidate: tuple[int, float, str] | None = None
                if (
                    not ripening_synthesized
                    and self._pipeline.audio_store is not None
                    and self._settings.has_gemini
                ):
                    prewarm_candidate = (
                        transition.current.tier.severity,
                        transition.current.score,
                        commune_code,
                    )
                return local_pending, prewarm_candidate

        async def _dispatch_all_clear(transition: RiskTransition) -> None:
            commune_code = transition.commune.code
            tier = transition.current.tier
            async with dispatch_sem:
                warned = [
                    sub
                    for sub in await self._pipeline.repo.subscriptions_for_commune(commune_code)
                    if sub.last_notified_risk_tier is not None
                    and sub.last_notified_risk_tier.severity >= self._escalate_from.severity
                ]
                if not warned:
                    return
                alert = SentinelAlert(
                    patrol_run_id=run.id,
                    commune_id=commune_code,
                    station_id=transition.current.station_id,
                    risk_tier=tier,
                    directive_title="All clear",
                    bulletin_text=all_clear_text(transition.commune, tier),
                    dispatched_at=datetime.now(timezone.utc),
                )
                dispatch_result = await self._dispatcher(alert, warned, False)
                delivered_ids = _delivered_chat_ids(dispatch_result, warned)
                for sub in warned:
                    if sub.telegram_chat_id in delivered_ids:
                        await self._pipeline.repo.touch_notified(
                            sub.telegram_chat_id, commune_code, tier, now
                        )
                log_event(
                    log,
                    "SENTINEL_ALL_CLEAR_DISPATCHED",
                    commune_code=commune_code,
                    risk_tier=tier.value,
                    recipients=len(delivered_ids),
                )

        prewarm_candidates: list[tuple[int, float, str]] = []
        if eligible:
            results = await asyncio.gather(*(_dispatch_transition(t) for t in eligible))
            for local_pending, prewarm_candidate in results:
                pending.extend(local_pending)
                if prewarm_candidate is not None:
                    prewarm_candidates.append(prewarm_candidate)

        # After escalations, and best-effort: an all clear must never block a warning.
        for outcome in await asyncio.gather(
            *(_dispatch_all_clear(t) for t in all_clear), return_exceptions=True
        ):
            if isinstance(outcome, Exception):
                log_event(log, "SENTINEL_ALL_CLEAR_FAILED", error=str(outcome))

        prewarm_candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
        prewarm_communes = [code for _, _, code in prewarm_candidates[:MAX_PREWARM_COMMUNES]]

        if prewarm_communes:
            semaphore = asyncio.Semaphore(4)

            async def _bounded_prewarm(code: str) -> None:
                async with semaphore:
                    await self._presynthesize_commune_audio(code)

            await asyncio.gather(
                *(_bounded_prewarm(code) for code in prewarm_communes),
                return_exceptions=True,
            )

        final_run = run.model_copy(
            update={
                "alerts_dispatched_count": len(pending),
                "execution_duration_ms": int((time.monotonic() - started) * 1000),
            }
        )
        if hasattr(self._pipeline.repo, "update_patrol_run"):
            run = await self._pipeline.repo.update_patrol_run(final_run)
        else:
            run = final_run

        alerts: list[SentinelAlert] = []
        for alert, assessment in pending:
            saved = alert.model_copy(update={"patrol_run_id": run.id})
            await self._pipeline.repo.save_sentinel_alert(saved)
            await self._pipeline.repo.save_alert_dispatch(
                alert.commune_id,
                assessment.risk_tier,
                assessment.directives[0].family if assessment.directives else "MONITOR",
                assessment.khmer_bulletin,
                assessment.audio.uri if assessment.audio else None,
                assessment.audio.duration_seconds if assessment.audio else None,
                alert.recipients_count,
            )
            alerts.append(saved)

        log_event(
            log,
            "SENTINEL_PATROL_RUN",
            run_id=run.id,
            stations_polled=run.stations_polled,
            communes_evaluated=run.communes_evaluated,
            alerts=run.alerts_dispatched_count,
            debounced=len(debounced),
            prewarmed_audio=len(prewarm_communes),
            duration_ms=run.execution_duration_ms,
        )
        return PatrolSummary(
            run=run, alerts=alerts, debounced=debounced, transitions=transitions
        )
