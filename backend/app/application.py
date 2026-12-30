import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.answers_maintenance import cleanup_if_ready, run_answers_maintenance
from app.api.answers import router as answers_router
from app.api.desktop import router as desktop_router
from app.api.health import router as health_router
from app.api.sessions import router as sessions_router
from app.config import Settings
from app.database import build_engine, database_is_ready, migration_heads
from app.desktop_bridge import DesktopRegistry
from app.desktop_bridge import router as bridge_router
from app.edge_auth import EdgeSecretBoundary
from app.errors import register_error_handlers
from app.host_agent import HostAgentClient
from app.lifecycle import LifecycleService
from app.lifecycle_worker import run_lifecycle
from app.runtime_lock import RuntimeLock
from app.schemas import ErrorResponse


def create_app(settings: Settings | None = None, *, agent_client=None) -> FastAPI:
    settings = settings if settings is not None else Settings()
    engine = build_engine(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        runtime_lock = None
        worker = None
        answer_maintenance = None
        stopping = asyncio.Event()
        try:
            _app.state.lifecycle_wakeup = asyncio.Event()
            _app.state.desktop_registry = DesktopRegistry()
            if settings.lifecycle_enabled:
                if not database_is_ready(engine, settings, _app.state.expected_schema_heads):
                    raise RuntimeError("Database migration is required before lifecycle startup.")
                runtime_lock = RuntimeLock(settings.database_path)
                runtime_lock.acquire()
                _app.state.runtime_lock = runtime_lock
                _app.state.lifecycle_service = LifecycleService(
                    engine, settings, agent_client or HostAgentClient(settings)
                )
                await asyncio.to_thread(_app.state.lifecycle_service.recover)
                worker = asyncio.create_task(run_lifecycle(_app.state, stopping))
            # Complete startup cleanup before accepting requests, then run each minute.
            await cleanup_if_ready(_app.state)
            answer_maintenance = asyncio.create_task(run_answers_maintenance(_app.state, stopping))
            yield
        finally:
            stopping.set()
            _app.state.lifecycle_wakeup.set()
            drained = await _app.state.desktop_registry.drain()
            if worker is not None:
                # Keep ownership until bounded in-flight host calls have finished.
                await worker
            if answer_maintenance is not None:
                await answer_maintenance
            if runtime_lock is not None and drained:
                runtime_lock.release()
            engine.dispose()
            if runtime_lock is not None and not drained:
                # Retain the state-held lock until process exit: another app
                # runtime must not own a database with an unclosed old screen.
                raise RuntimeError("Desktop shutdown was not confirmed; terminate this process.")

    application = FastAPI(
        title="One Click API",
        version="0.1.0",
        description=(
            "Anonymous sessions, exclusive VM desktop access and durable reset lifecycle."
        ),
        docs_url="/docs" if settings.api_docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.api_docs_enabled else None,
        lifespan=lifespan,
        responses={422: {"model": ErrorResponse}},
    )
    application.state.settings = settings
    application.state.engine = engine
    application.state.expected_schema_heads = migration_heads(settings)
    register_error_handlers(application)
    application.add_middleware(
        EdgeSecretBoundary, secret=settings.origin_shared_secret.get_secret_value()
    )
    application.include_router(health_router)
    application.include_router(sessions_router)
    application.include_router(answers_router)
    application.include_router(desktop_router)
    application.include_router(bridge_router)
    return application
