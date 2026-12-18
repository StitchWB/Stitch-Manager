"""FastAPI application factory, lifespan, and entry point.

Start the server from the CLI::

    # from python/ directory
    uvicorn stitch_backend.main:app --reload --port 25584

    # or via the installed script
    stitch-backend

The app exposes:
    GET  /health               — liveness probe
    GET  /api/cmd/             — list registered commands
    POST /api/{name}           — dispatch a command (analogue of backend invoke)
    WS   /api/events           — EventBus broadcast to frontend
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from stitch_backend import startup, workers
from stitch_backend.api.middleware import install_middleware
from stitch_backend.api.router import api_router
from stitch_backend.app_setup import install_local_middleware, register_meta_routes
from stitch_backend.config import Settings, get_settings
from stitch_backend.database import create_all_tables, dispose_engine
from stitch_backend.domains.ai_proxy.litellm_gateway import create_litellm_gateway_router
from stitch_backend.domains.plugin_distribution import distribution_proxy
from stitch_backend.instance_lock import acquire_instance_lock
from stitch_backend.logging_config import configure_logging

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Startup and shutdown hooks. Step order is load-bearing."""
    settings = get_settings()

    configure_logging(settings.log_level)
    await startup.log_startup_banner(settings)

    # Single-instance guard: exactly one live backend may write a given
    # SQLite file.  Must run BEFORE the first DB write (create_all_tables and
    # every migration below).  Raises InstanceLockHeldError — aborting startup
    # — when another live process owns this database; instances on different
    # ports otherwise share stitch.db silently (sqlite multi-writer hazard).
    # Payload port is diagnostic: run_gui binds STITCH_API_PORT while the
    # console-script entry uses settings.port — prefer the actual bind port.
    instance_lock = acquire_instance_lock(
        settings.database_url,
        int(os.environ.get("STITCH_API_PORT", str(settings.port))),
    )

    try:
        flush_tasks = await _startup_migrations_and_workers(settings)
    except BaseException:
        # Startup aborted after the lock was acquired (uvicorn normally exits
        # the process here, but embedded/test runners may not) — release so a
        # retry in the same process is not blocked by our own stale handle.
        if instance_lock is not None:
            instance_lock.release()
        raise

    try:
        yield
    finally:
        try:
            logger.info("Stitch Backend shutting down …")
            await _shutdown_best_effort(flush_tasks)
        finally:
            # The OS releases this lock when the real process exits, but
            # embedded/test runners can keep the process alive.  Release must
            # therefore be unconditional even when a shutdown step fails.
            if instance_lock is not None:
                instance_lock.release()


_FlushTasks = tuple[
    "asyncio.Task[None]",
    "asyncio.Task[None]",
    "asyncio.Task[None]",
    "asyncio.Task[None]",
]


async def _stop_key_health_probe_worker() -> None:
    from stitch_backend.domains.key_health.probe_worker import KeyHealthProbeWorker

    await KeyHealthProbeWorker.stop()


async def _shutdown_best_effort(flush_tasks: _FlushTasks) -> None:
    """Run shutdown steps independently; one bad hook must not skip the rest.

    The step order remains the load-bearing order used before, but ordinary
    step failures are logged and shutdown continues.  BaseException
    (notably cancellation) is deliberately not swallowed; the lifespan's outer
    ``finally`` still releases the instance lock in that case.
    """
    (
        proxy_key_flush_task,
        group_usage_flush_task,
        request_log_prune_task,
        sandbox_idle_task,
    ) = flush_tasks

    steps: list[tuple[str, Callable[[], Awaitable[object]]]] = [
        ("replenishment service stop", startup.stop_replenishment_service),
        ("plugin hosts/sidecars stop", startup.stop_plugin_hosts_and_sidecars),
        ("scheduler worker stop", startup.stop_scheduler_worker),
        ("gateway workers stop", startup.stop_gateway_workers),
        ("opencode guard stop", startup.stop_opencode_guard),
        ("key-health probe worker stop", _stop_key_health_probe_worker),
        ("proxy-key flush task stop", lambda: workers.stop_task(proxy_key_flush_task)),
        ("group-usage flush task stop", lambda: workers.stop_task(group_usage_flush_task)),
        ("request-log prune task stop", lambda: workers.stop_task(request_log_prune_task)),
        ("sandbox idle task stop", lambda: workers.stop_task(sandbox_idle_task)),
        ("app-stopping event", startup.emit_app_stopping),
        ("database engine dispose", dispose_engine),
    ]
    for description, step in steps:
        try:
            await step()
        except Exception:
            logger.exception("shutdown step failed: %s — continuing best-effort", description)


async def _startup_migrations_and_workers(settings: Settings) -> _FlushTasks:
    """DB migrations, seeding, and worker startup.  Step order is load-bearing.

    Split out of the lifespan so the single-instance lock can be released on
    a mid-startup failure without re-indenting this sequence.
    """
    # Dev convenience; production uses Alembic.
    await create_all_tables()

    await startup.seed_permission_defaults()
    await startup.bootstrap_initial_admin(settings)
    await startup.bootstrap_operator_password(settings)
    await startup.log_runtime_security_posture(settings)
    await startup.migrate_plaintext_secrets()
    await startup.run_legacy_auto_migration()
    await startup.run_ai_gateway_auto_migration()
    await startup.backfill_desktop_gateway_instance_shared(settings)
    await startup.migrate_legacy_group_usage()
    await startup.convert_legacy_labels()
    await startup.auto_create_public_models()
    await startup.reconcile_role_catalog()
    await startup.run_plugin_distribution_startup()
    await startup.seed_partner_channels()
    await startup.ensure_scheduler_tables()
    startup.import_command_modules()
    startup.register_turnstile_sidecar()
    await startup.start_service_plugins()
    await startup.ensure_local_chat_token()
    startup.prewarm_shardx()
    startup.log_discovered_providers()
    await startup.init_icloud_pool()
    await startup.init_outlook_pool()
    await startup.restore_holone_config()
    await startup.restore_compression_config()
    await startup.start_gateway_workers()
    await startup.start_opencode_guard_if_enabled()

    from stitch_backend.domains.key_health.probe_worker import KeyHealthProbeWorker

    await KeyHealthProbeWorker.start(interval_seconds=86400)

    proxy_key_flush_task = asyncio.create_task(workers.proxy_key_flush_loop())
    group_usage_flush_task = asyncio.create_task(workers.group_usage_flush_loop())
    request_log_prune_task = asyncio.create_task(workers.request_log_prune_loop())
    sandbox_idle_task = asyncio.create_task(workers.sandbox_idle_stop_loop())

    await startup.emit_app_started(settings)

    return (
        proxy_key_flush_task,
        group_usage_flush_task,
        request_log_prune_task,
        sandbox_idle_task,
    )


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title="Stitch Manager v2",
        version="0.2.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_local_middleware(app, settings)
    install_middleware(app)

    app.include_router(api_router)
    # Raw distribution-server passthrough, mounted outside /api on purpose.
    app.include_router(distribution_proxy.router)
    litellm_gateway = create_litellm_gateway_router(settings)
    if litellm_gateway is not None:
        app.include_router(litellm_gateway)

    register_meta_routes(app)

    from stitch_backend.domains.plugin_runtime.dev_watch import (
        dev_watch_enabled,
        install_plugin_watch,
    )

    if dev_watch_enabled():
        install_plugin_watch(app)

    return app


app = create_app()


def run() -> None:
    """Entry point for ``stitch-backend`` console script."""
    settings = get_settings()
    uvicorn.run(
        "stitch_backend.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
        log_level=settings.log_level.lower(),
        access_log=False,
    )


if __name__ == "__main__":
    run()
