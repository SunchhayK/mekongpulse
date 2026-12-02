"""FastAPI application factory (TRD §2.2 presentation layer).

Wires settings, repository, StateStore, TaskQueue, OpenTelemetry tracing,
pipeline, sentinel, and (when a token is present) the Telegram webhook
application. Everything heavy is injectable so tests can run offline against
the in-memory repository and mock transports.
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from mekong_shared.cache import create_state_store
from mekong_shared.config import Settings, get_settings
from mekong_shared.earth_engine import EarthEngineService
from mekong_shared.logging_utils import configure_logging, log_event
from mekong_shared.models import RiskTier, SentinelAlert
from mekong_shared.pipeline import Pipeline
from mekong_shared.repository import create_audio_store, create_repository
from mekong_shared.satellite_inspector import SatelliteInspector
from mekong_shared.security import new_trace_id, parse_traceparent
from mekong_shared.sentinel import SentinelPatrol
from mekong_shared.tasks import create_task_queue
from mekong_shared.telemetry import configure_tracing
from mekong_shared.watch import run_watch

from .problems import register_exception_handlers
from .routers import (
    alerts,
    analytics,
    communes,
    health,
    officer,
    patrol,
    scenarios,
    subscriptions,
    tasks,
    telegram,
    telemetry,
    watch,
)

log = logging.getLogger("mekongpulse.backend")


def create_app(
    *,
    settings: Settings | None = None,
    repo=None,
    pipeline: Pipeline | None = None,
    telegram_app=None,
    state_store=None,
    task_queue=None,
    earth_engine: EarthEngineService | None = None,
    satellite_inspector: SatelliteInspector | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    logger = configure_logging("mekong-backend")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = app_settings
        store = state_store or create_state_store(app_settings)
        app.state.state_store = store
        app.state.earth_engine = earth_engine or EarthEngineService(
            settings=app_settings,
            state_store=store,
        )

        repository = repo or create_repository(app_settings)
        await repository.init()
        app.state.repo = repository

        pl = pipeline
        if pl is None:
            pl = Pipeline(
                settings=app_settings,
                repo=repository,
                audio_store=create_audio_store(app_settings),
                state_store=store,
            )
        app.state.pipeline = pl
        app.state.satellite_inspector = satellite_inspector or SatelliteInspector(
            pl, app.state.earth_engine
        )
        await pl.ensure_seeded()

        tg = telegram_app
        if tg is None and app_settings.has_telegram:
            try:
                from mekong_bot.app import build_application

                tg = build_application(app_settings, pipeline=pl, repo=repository)
                if tg is not None:
                    await tg.initialize()
            except Exception as exc:  # noqa: BLE001 - bot is optional at runtime
                log_event(logger, "TELEGRAM_INIT_FAILED", error=str(exc))
                tg = None
        app.state.telegram_app = tg

        async def _local_watch_handler(
            commune_code: str, trigger: str, previous_tier: str | None
        ) -> None:
            try:
                prev = RiskTier(previous_tier) if previous_tier else None
                await run_watch(pl, commune_code, trigger=trigger, previous_tier=prev)
            except Exception:  # noqa: BLE001 - watch draft must never break patrol
                log.exception("automatic watch run failed for commune %s", commune_code)

        async def _local_dispatch_handler(alert_payload: dict, chat_ids: list[str]) -> None:
            if tg is None:
                return
            try:
                from mekong_bot.dispatcher import dispatch_alert_batch

                alert = SentinelAlert.model_validate(alert_payload)
                await dispatch_alert_batch(pl, tg.bot, alert, chat_ids)
            except Exception:  # noqa: BLE001
                log.exception("local dispatch batch failed")

        queue = task_queue or create_task_queue(
            app_settings,
            watch_handler=_local_watch_handler,
            dispatch_handler=_local_dispatch_handler,
        )
        app.state.task_queue = queue

        dispatcher = None
        if tg is not None:
            try:
                from mekong_bot.dispatcher import make_telegram_dispatcher

                dispatcher = make_telegram_dispatcher(pl, tg.bot, task_queue=queue)
            except Exception as exc:  # noqa: BLE001
                log_event(logger, "DISPATCHER_INIT_FAILED", error=str(exc))
        app.state.sentinel = SentinelPatrol(
            pl,
            settings=app_settings,
            dispatcher=dispatcher,
            state_store=pl.state_store or store,
        )

        log_event(
            logger,
            "BACKEND_STARTED",
            environment=app_settings.environment,
            repository=app_settings.repository_backend or "auto",
        )
        try:
            yield
        finally:
            if tg is not None:
                try:
                    await tg.shutdown()
                except Exception:  # noqa: BLE001
                    pass
            try:
                await store.close()
            except Exception:  # noqa: BLE001
                pass
            await repository.close()

    app = FastAPI(title="MekongPulse API", version="1.0.0", lifespan=lifespan)
    configure_tracing(app, app_settings, service_name="mekong-backend")
    # Large JSON (risk map, scenario simulate) for clients not behind Firebase CDN.
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)

    @app.middleware("http")
    async def trace_middleware(request: Request, call_next):
        trace_id = parse_traceparent(request.headers.get("traceparent")) or new_trace_id()
        request.state.trace_id = trace_id
        started = time.monotonic()
        response = await call_next(request)
        duration_ms = int((time.monotonic() - started) * 1000)
        response.headers["traceparent"] = (
            f"00-{trace_id}-{new_trace_id()[:16]}-01"
        )
        if request.url.path.startswith("/api/"):
            log_event(
                logger,
                "HTTP_REQUEST",
                trace_id=trace_id,
                duration_ms=duration_ms,
                method=request.method,
                path=request.url.path,
                status=response.status_code,
            )
        return response

    app.include_router(health.router)
    app.include_router(telemetry.router)
    app.include_router(communes.router)
    app.include_router(subscriptions.router)
    app.include_router(patrol.router)
    app.include_router(alerts.router)
    app.include_router(alerts.digest_router)
    app.include_router(analytics.router)
    app.include_router(tasks.router)
    app.include_router(telegram.router)
    app.include_router(officer.router)
    app.include_router(watch.router)
    app.include_router(watch.cap_router)
    app.include_router(scenarios.router)

    if not app_settings.is_production:
        app_settings.audio_dir.mkdir(parents=True, exist_ok=True)
        app.mount("/audio", StaticFiles(directory=str(app_settings.audio_dir)), name="audio")

    return app
