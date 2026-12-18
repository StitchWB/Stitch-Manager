"""Lifespan step helpers for the FastAPI app.

Each function is one startup or shutdown step called from
:func:`stitch_backend.main.lifespan` in a fixed, load-bearing order.
Fault-isolated steps (try/except + warning) must never fail the boot;
unwrapped steps propagate errors by design.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from stitch_backend.config import Settings

logger = logging.getLogger(__name__)


_STARTUP_POSTURE_WARNING_CODES = frozenset({
    "desktop-mode-network-exposure",
    "proxy-trust-wildcard",
    "proxy-trust-invalid",
    "vds-proxy-trust-missing",
})


def _log_posture_warnings(posture: dict, *, only_codes: frozenset[str] | None = None) -> None:
    for warning in posture.get("warnings", []):
        if only_codes is not None and warning.get("code") not in only_codes:
            continue
        logger.warning(
            "SECURITY WARNING [%s]: %s",
            warning.get("code", "unknown"),
            warning.get("message", "unspecified deployment risk"),
        )


async def log_startup_banner(settings: Settings) -> None:
    try:
        from stitch_backend.version import __version__
        logger.info("Stitch Backend v%s starting — port=%d  db=%s", __version__, settings.port, settings.database_url)
    except ImportError:
        logger.info("Stitch Backend (dev) starting — port=%d  db=%s", settings.port, settings.database_url)

    # The profile is a machine-checkable security contract.  Impossible
    # combinations fail startup here; merely risky-but-supported combinations
    # are loud warnings rather than hidden state.
    from stitch_backend.core.security_posture import (
        assert_deployment_invariants,
        build_base_security_posture,
    )

    assert_deployment_invariants(settings)
    posture = build_base_security_posture(settings)
    logger.info(
        "Deployment posture: profile=%s bind=%s exposure=%s authRequiredConfigured=%s",
        posture["profile"],
        posture["bindHost"] or "(unset)",
        posture["bindExposure"],
        posture["authRequiredConfigured"],
    )
    _log_posture_warnings(posture, only_codes=_STARTUP_POSTURE_WARNING_CODES)


async def log_runtime_security_posture(settings: Settings) -> None:
    """Log effective runtime posture once auth/operator state is available.

    Static network-exposure warnings are already emitted by the startup banner;
    this step adds the database-backed parts (effective auth policy, operator
    proof, guard mode) and reports warnings that only become knowable then.
    """
    try:
        from stitch_backend.core.security_posture import build_security_posture

        posture = await build_security_posture(settings)
        logger.info(
            "Effective security posture: profile=%s authRequired=%s desktopTrust=%s "
            "operatorSecret=%s guardMode=%s proxyTrust=%s",
            posture["profile"],
            posture["authRequired"],
            posture["desktopTrustActive"],
            posture["operatorSecretConfigured"],
            posture["guardMode"],
            posture["proxyTrust"]["scope"],
        )
        for warning in posture.get("warnings", []):
            if warning.get("code") not in _STARTUP_POSTURE_WARNING_CODES:
                logger.warning(
                    "SECURITY WARNING [%s]: %s",
                    warning.get("code", "unknown"),
                    warning.get("message", "unspecified deployment risk"),
                )
    except Exception as exc:  # noqa: BLE001 — posture visibility must not break boot
        logger.warning("Security posture evaluation skipped: %s", exc)


async def seed_permission_defaults() -> None:
    # Idempotent: also inserts keys added by upgrades so new keys appear automatically.
    try:
        from stitch_backend.database import get_db
        from stitch_backend.domains.auth.permissions import seed_defaults

        # Startup-only, but uniform shielded lifecycle: get_db auto-commits on success.
        async with get_db() as _db:
            await seed_defaults(_db)
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Permission seed skipped: %s", _exc)


async def bootstrap_initial_admin(settings: Settings) -> None:
    # No-op when auth is off (desktop single-user mode); password is never logged.
    if settings.auth_enabled and settings.admin_password:
        try:
            from stitch_backend.database import get_db
            from stitch_backend.domains.auth.service import bootstrap_admin

            # Startup-only, but uniform shielded lifecycle: get_db auto-commits
            # on success; nothing is staged when bootstrap_admin returns None.
            async with get_db() as _db:
                created = await bootstrap_admin(_db, settings.admin_password)
                if created is not None:
                    logger.info(
                        "Auth bootstrap: created initial admin user %r",
                        created.username,
                    )
        except Exception as _exc:  # noqa: BLE001
            logger.warning("Auth bootstrap skipped: %s", _exc)


async def bootstrap_operator_password(settings: Settings) -> None:
    """Seed the dedicated security operator password hash from the environment.

    Out-of-band bootstrap path for zero-state installs: when
    ``STITCH_OPERATOR_PASSWORD`` is set and no dedicated hash exists yet, the
    hash is written at startup so first-admin setup / approvals can be proofed
    without any API-only self-bootstrap.  Once a hash exists this is a no-op
    (rotation requires the current-password proof).  Never logged.  Note the
    capability split: once seeded, the dedicated password becomes the ONLY
    accepted operator approval proof (account passwords stop qualifying), so
    the variable must only be set when that separation is intended.
    """
    if not settings.operator_password:
        return
    try:
        from stitch_backend.domains.security_guard.commands import (
            _operator_password_hash,
            _store_operator_password,
        )

        if len(settings.operator_password) < 8:
            logger.warning(
                "STITCH_OPERATOR_PASSWORD shorter than 8 characters — operator seed skipped"
            )
            return
        if await _operator_password_hash() is None:
            await _store_operator_password(settings.operator_password)
            logger.info("Security operator password seeded from environment bootstrap")
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Operator password bootstrap skipped: %s", _exc)


async def migrate_plaintext_secrets() -> None:
    # Idempotent: re-encrypts plaintext rows left from before EncryptedText, skips encrypted ones.
    try:
        from stitch_backend.security.fernet_at_rest import migrate_plaintext_to_encrypted
        await migrate_plaintext_to_encrypted()
    except Exception as _exc:
        logger.error("Encrypted-at-rest migration failed: %s", _exc)


async def run_legacy_auto_migration() -> None:
    """L2 final wave: drain ``ai_proxy_accounts`` → ai_gateway credentials.

    Delegates to :func:`legacy_accounts_api.run_final_conversion` which:
    - Checks if the legacy table exists (PRAGMA) and has rows.
    - Converts each row via ``create_account`` (dedupes by fingerprint).
    - On success: DELETE the rows (table stays empty/inert, never dropped).
    - On failure: warn + keep rows + set ``conversion_failed`` flag.

    Idempotent — safe to call on every boot. On any exception → warning +
    continue (boot must never fail).
    """
    try:
        from stitch_backend.database import get_db
        from stitch_backend.domains.ai_proxy.legacy_accounts_api import (
            run_final_conversion,
        )

        # Startup-only, but uniform shielded lifecycle: get_db auto-commits on
        # success; with zero legacy rows nothing is staged, so the commit is a no-op.
        async with get_db() as _db:
            await run_final_conversion(_db)
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Legacy auto-migration skipped: %s", _exc)


async def run_ai_gateway_auto_migration() -> None:
    """One-time legacy → ai_gateway backfill, guarded by a settings flag.

    Runs :func:`ai_gateway.migration.migrate_legacy_credentials` (additive,
    idempotent, read-only on legacy stores) on the first boot only.  The
    ``ai_gateway_migration_v1_done`` flag is written after a successful
    pass, so later boots skip the work entirely and a failed pass retries
    on the next boot.

    On any exception → warning + continue (boot must never fail).
    """
    try:
        from stitch_backend.database import get_db
        from stitch_backend.domains.ai_gateway.migration import (
            migrate_legacy_credentials,
        )
        from stitch_backend.domains.settings.service import SettingsService

        # Startup-only, but uniform shielded lifecycle: get_db auto-commits on success.
        async with get_db() as _db:
            settings = await SettingsService(_db).get_all()
            if settings.get("ai_gateway_migration_v1_done"):
                return
            await migrate_legacy_credentials(_db)
            await SettingsService(_db).update(
                {"ai_gateway_migration_v1_done": True}
            )
    except Exception as _exc:  # noqa: BLE001
        logger.warning("AI Gateway auto-migration skipped: %s", _exc)


async def backfill_desktop_gateway_instance_shared(settings: Settings) -> None:
    """One-time desktop-only backfill for pre-fix owner-bound gateway rows.

    ``desktop_mode`` is the explicit single-user machine marker (never set on
    the VDS).  The backfill is guarded by a settings flag so an operator can
    still intentionally claim rows later with ``gateway_claim_legacy`` without
    startup undoing that explicit choice on every boot.  Hosted/multi-user
    backends return before touching any row.
    """
    if not settings.desktop_mode:
        return
    try:
        from stitch_backend.database import get_db
        from stitch_backend.domains.ai_gateway.ownership import (
            backfill_desktop_instance_shared,
        )
        from stitch_backend.domains.settings.service import SettingsService

        # Startup-only, but uniform shielded lifecycle: get_db auto-commits on success.
        async with get_db() as _db:
            settings_service = SettingsService(_db)
            stored = await settings_service.get_all()
            if stored.get("ai_gateway_desktop_shared_backfill_v1_done"):
                return
            counts = await backfill_desktop_instance_shared(_db)
            await settings_service.update(
                {"ai_gateway_desktop_shared_backfill_v1_done": True}
            )
            if any(counts.values()):
                logger.info(
                    "AI Gateway desktop ownership backfill: %s",
                    counts,
                )
    except Exception as _exc:  # noqa: BLE001
        logger.warning("AI Gateway desktop ownership backfill skipped: %s", _exc)


async def migrate_legacy_group_usage() -> None:
    # Idempotent (INSERT OR IGNORE) copy into group_usage_by_model (model='').
    try:
        from stitch_backend.database import get_db
        from stitch_backend.domains.ai_gateway.usage_tracker import (
            migrate_legacy_group_usage,
        )

        # Startup-only, but uniform shielded lifecycle: get_db auto-commits on success.
        async with get_db() as _db:
            await migrate_legacy_group_usage(_db)
    except Exception as _exc:  # noqa: BLE001
        logger.warning("group_usage migration skipped: %s", _exc)


async def convert_legacy_labels() -> None:
    # Runs after the legacy auto-migration so freshly migrated rows get converted too.
    try:
        from stitch_backend.database import get_db
        from stitch_backend.domains.ai_proxy.legacy_accounts_api import convert_legacy_labels

        # Startup-only, but uniform shielded lifecycle: get_db auto-commits on
        # success; zero converted rows means nothing was staged.
        async with get_db() as _db:
            converted = await convert_legacy_labels(_db)
            if converted:
                logger.info("Legacy label conversion: %d rows migrated", converted)
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Legacy label conversion skipped: %s", _exc)


async def auto_create_public_models() -> None:
    # Success removes the LiteLLM-config fallback in litellm_executor.models(); failure keeps it.
    try:
        from stitch_backend.domains.ai_proxy.litellm_executor import (
            auto_create_public_models_from_config,
        )
        await auto_create_public_models_from_config()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("PublicModel auto-create skipped: %s", _exc)


async def reconcile_role_catalog() -> None:
    # Seed and materialize rb/* virtual role models, best-effort.
    # The ReformBoss endpoint is optional (especially in dev/test installs), so
    # reconciliation is idempotent and absent-tolerant; failure must never
    # prevent application startup.
    try:
        from stitch_backend.database import run_in_session
        from stitch_backend.domains.ai_gateway.role_catalog_service import RoleCatalogService

        async def _reconcile(session):
            return await RoleCatalogService(session).reconcile_all()

        stats = await run_in_session(_reconcile)
        logger.info("Role catalog reconciliation: %s", stats)
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Role catalog reconciliation skipped: %s", _exc)


async def run_plugin_distribution_startup() -> None:
    # Activate → heartbeat → sync; never blocks startup.
    try:
        from stitch_backend.domains.plugin_distribution import run_startup_sequence
        await run_startup_sequence()
    except Exception as _exc:
        logger.warning("Plugin distribution startup skipped: %s", _exc)


async def seed_partner_channels() -> None:
    # Idempotent by url; afterwards admin CRUD on the server is the source of truth.
    try:
        from stitch_backend.domains.community.partner_service import (
            seed_partner_channels,
        )
        await seed_partner_channels()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Partner channel seed skipped: %s", _exc)


async def ensure_scheduler_tables() -> None:
    # Raw SQL, not ORM models.
    from stitch_backend.database import get_db
    from stitch_backend.domains.scheduler.service import ensure_tables as _sched_tables

    # Startup-only, but uniform shielded lifecycle (ensure_tables commits internally).
    async with get_db() as _db:
        await _sched_tables(_db)


def import_command_modules() -> None:
    # Import command modules so @register_command decorators fire.
    import stitch_backend.domains.account_status.commands  # noqa: F401
    import stitch_backend.domains.accounts.commands  # noqa: F401
    import stitch_backend.domains.activation.commands  # noqa: F401
    import stitch_backend.domains.ai_gateway.commands  # noqa: F401
    import stitch_backend.domains.ai_gateway.migration_commands  # noqa: F401
    import stitch_backend.domains.ai_proxy.commands  # noqa: F401
    try:
        import stitch_backend.domains.ai_proxy.zai_token_commands  # noqa: F401
    except ImportError:  # open-core: zai token commands are a closed module
        pass
    import stitch_backend.domains.api_keys.commands  # noqa: F401
    import stitch_backend.domains.auth.commands  # noqa: F401
    import stitch_backend.domains.auth.telegram_commands  # noqa: F401
    import stitch_backend.domains.aws_accounts.commands  # noqa: F401
    import stitch_backend.domains.background_manager.commands  # noqa: F401
    import stitch_backend.domains.browser.commands  # noqa: F401
    import stitch_backend.domains.community.channel_commands  # noqa: F401
    import stitch_backend.domains.community.commands  # noqa: F401
    import stitch_backend.domains.composed_flows.commands  # noqa: F401
    import stitch_backend.domains.email.commands  # noqa: F401
    import stitch_backend.domains.google_sheets.oauth_commands  # noqa: F401
    import stitch_backend.domains.groups.commands  # noqa: F401
    import stitch_backend.domains.icloud_email_pool.commands  # noqa: F401
    import stitch_backend.domains.key_health.commands  # noqa: F401
    import stitch_backend.domains.keys.commands  # noqa: F401
    import stitch_backend.domains.kiro_patch.commands  # noqa: F401
    import stitch_backend.domains.kiro_proxy.commands  # noqa: F401
    import stitch_backend.domains.logging.commands  # noqa: F401
    import stitch_backend.domains.mcp_bridge.commands  # noqa: F401
    import stitch_backend.domains.oauth.commands  # noqa: F401
    import stitch_backend.domains.opencode_config.commands  # noqa: F401
    try:
        import stitch_backend.domains.opencode_guard.commands  # noqa: F401
    except ImportError:  # open-core: opencode guard is a closed module
        pass
    import stitch_backend.domains.outlook_mailbox_pool.commands  # noqa: F401
    import stitch_backend.domains.patcher.commands  # noqa: F401
    import stitch_backend.domains.plugin_distribution.commands  # noqa: F401
    import stitch_backend.domains.plugin_distribution.community_commands  # noqa: F401
    import stitch_backend.domains.plugin_distribution.grant_commands  # noqa: F401
    import stitch_backend.domains.plugin_distribution.local_install_commands  # noqa: F401
    import stitch_backend.domains.plugin_distribution.marketplace_commands  # noqa: F401
    import stitch_backend.domains.plugin_distribution.override_commands  # noqa: F401
    import stitch_backend.domains.plugin_distribution.release_preview  # noqa: F401
    import stitch_backend.domains.plugin_distribution.source_commands  # noqa: F401
    import stitch_backend.domains.plugin_distribution.submission_commands  # noqa: F401
    import stitch_backend.domains.plugin_runtime.sandbox_commands  # noqa: F401

    # Imported after totp.commands so the explicit install finds and wraps the registered built-ins.
    import stitch_backend.domains.plugin_runtime.totp_dual  # noqa: F401
    import stitch_backend.domains.profiles.commands  # noqa: F401
    import stitch_backend.domains.prompts.commands  # noqa: F401
    import stitch_backend.domains.proxy_library.commands  # noqa: F401
    import stitch_backend.domains.python_jobs.commands  # noqa: F401
    try:
        import stitch_backend.domains.registration.commands  # noqa: F401
    except ImportError:  # open-core: registration domain is a closed module
        pass
    import stitch_backend.domains.replenishment.commands  # noqa: F401
    import stitch_backend.domains.router.commands  # noqa: F401
    import stitch_backend.domains.scenarios.commands  # noqa: F401
    import stitch_backend.domains.scheduler.commands  # noqa: F401
    import stitch_backend.domains.security_audit.commands  # noqa: F401
    import stitch_backend.domains.security_guard.commands  # noqa: F401
    import stitch_backend.domains.settings.commands  # noqa: F401
    import stitch_backend.domains.totp.commands  # noqa: F401
    from stitch_backend.domains.plugin_runtime.totp_dual import (
        install_totp_dual_routing,
    )

    install_totp_dual_routing()
    try:
        import stitch_backend.domains.turnstile_solver.commands  # noqa: F401
    except ImportError:  # open-core: turnstile solver is a closed module
        pass
    import stitch_backend.domains.utility.commands  # noqa: F401
    import stitch_backend.domains.utility.file_dialogs  # noqa: F401
    import stitch_backend.domains.utility.stubs  # noqa: F401
    from stitch_backend.core.command_registry import get_command_meta, list_commands
    commands = list_commands()
    readonly_count = sum(1 for c in commands if get_command_meta(c).readonly)
    logger.info("Registered %d command(s), %d readonly", len(commands), readonly_count)
    logger.debug("Registered commands: %s", commands)


def register_turnstile_sidecar() -> None:
    # Registers sidecar specs with the supervisor so stop_all() on shutdown knows every sidecar.
    try:
        from stitch_backend.domains.turnstile_solver.service import (
            register_sidecar as _register_turnstile,
        )

        _register_turnstile()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Sidecar registration skipped: %s", _exc)


async def start_service_plugins() -> None:
    # Scans plugins-local/ (unsigned in dev) and plugins/ (signed); unhealthy plugins are skipped.
    try:
        from stitch_backend.domains.plugin_runtime.discovery import (
            start_service_plugins,
        )

        await start_service_plugins()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Service plugin discovery skipped: %s", _exc)


async def ensure_local_chat_token() -> None:
    # Per-install token replaces the shared static bearer for the chat endpoint.
    try:
        from stitch_backend.domains.ai_proxy.chat_router import (
            ensure_local_chat_token as _ensure_chat_token,
        )

        await _ensure_chat_token()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Local chat token init skipped: %s", _exc)


def prewarm_shardx() -> None:
    # Prewarms the ~1s shardx import so the first browser probe/launch doesn't stall the UI.
    import threading as _threading

    def _prewarm_shardx() -> None:
        try:
            import shardx  # noqa: F401
        except Exception:  # noqa: BLE001 — optional dependency
            pass

    _threading.Thread(target=_prewarm_shardx, daemon=True, name="shardx-prewarm").start()


def log_discovered_providers() -> None:
    from stitch_backend.core.command_registry import scan_providers
    providers = scan_providers()
    if providers:
        logger.info("Discovered %d provider(s): %s", len(providers), list(providers.keys()))


async def init_icloud_pool() -> None:
    # Registers the bridge, then restores saved credentials for automatic re-authentication.
    try:
        from stitch_backend.database import get_db as _get_db
        from stitch_backend.domains.icloud_email_pool.service import get_icloud_pool_service
        icloud_svc = get_icloud_pool_service()
        icloud_svc.register_bridge()

        async def _load_icloud_settings():
            # Startup-only read, but uniform shielded lifecycle (exit commit is a no-op).
            async with _get_db() as _db:
                from stitch_backend.domains.settings.service import SettingsService
                _settings = await SettingsService(_db).get_all()
            apple_id = _settings.get("icloudAppleId", "")
            app_pw   = _settings.get("icloudAppPassword", "")
            enabled  = _settings.get("icloudEnabled", False)
            if enabled and apple_id and app_pw and app_pw != "********":
                icloud_svc.configure(apple_id=apple_id, app_password=app_pw)
                logger.info("iCloud pool service pre-configured for %s", apple_id)

        await _load_icloud_settings()
    except Exception as _exc:
        logger.warning("iCloud pool service init skipped: %s", _exc)


async def init_outlook_pool() -> None:
    # Registers the outlook mailbox pool bridge (dequeue + mark-unusable) for the outlook_pool email strategy.
    try:
        from stitch_backend.domains.outlook_mailbox_pool.service import (
            get_outlook_mailbox_pool_service,
        )

        get_outlook_mailbox_pool_service().register_bridge()
    except Exception as _exc:
        logger.warning("Outlook mailbox pool bridge init skipped: %s", _exc)


async def restore_holone_config() -> None:
    # Restores persisted config (enabled/mode) into the singleton.
    try:
        from stitch_backend.database import get_db as _get_db_holone
        from stitch_backend.domains.ai_proxy.holone_service import get_holone_service
        from stitch_backend.domains.background_manager.store import load_config as _load_bm_config

        # Startup-only read, but uniform shielded lifecycle (exit commit is a no-op).
        async with _get_db_holone() as _db:
            _config = await _load_bm_config(_db)
        _svc = get_holone_service()
        _svc.config.enabled = _config.holone_enabled
        _svc.config.mode = _config.holone_mode
    except Exception as _exc:
        logger.warning("HoloNe config restore skipped: %s", _exc)


async def restore_compression_config() -> None:
    # Restores persisted config into the cached singleton.
    try:
        from stitch_backend.database import get_db as _get_db_comp
        from stitch_backend.domains.ai_proxy.compression.service import (
            get_compression_service,
        )
        from stitch_backend.domains.background_manager.store import load_config as _load_bm_config

        # Startup-only read, but uniform shielded lifecycle (exit commit is a no-op).
        async with _get_db_comp() as _db:
            _config = await _load_bm_config(_db)
        _csvc = get_compression_service()
        _csvc.config.enabled = _config.compression_enabled
        _csvc.config.rtk_enabled = _config.rtk_enabled
        _csvc.config.caveman_enabled = _config.caveman_enabled
        _csvc.config.caveman_level = _config.caveman_level
        _csvc.config.input_compression_enabled = _config.input_compression_enabled
        _csvc.config.output_compression_enabled = _config.output_compression_enabled
        _csvc.config.preserve_system_prompt = _config.preserve_system_prompt
        _csvc.config.auto_trigger_threshold = _config.auto_trigger_threshold
    except Exception as _exc:
        logger.warning("Compression config restore skipped: %s", _exc)


async def start_gateway_workers() -> None:
    # Each worker starts behind its own guard: a single failure must not take
    # the whole gateway supervision down — silent total death is how the
    # catalog went stale unnoticed in the first place.
    async def _start_one(name: str, starter: Any) -> bool:
        try:
            await starter()
            return True
        except Exception as _exc:
            logger.warning("AI Gateway worker %s failed to start: %s", name, _exc)
            return False

    from stitch_backend.domains.ai_gateway.discovery_worker import DiscoveryWorker
    from stitch_backend.domains.ai_gateway.plugin_bridge import PluginBridgeWorker
    from stitch_backend.domains.ai_gateway.probe_worker import ProbeWorker
    from stitch_backend.domains.ai_gateway.velly_bridge import VellyBridgeWorker

    started = []
    for name, starter in (
        ("discovery", lambda: DiscoveryWorker.start(interval_seconds=3600)),
        ("probe", lambda: ProbeWorker.start(interval_seconds=300)),
        ("velly-bridge", VellyBridgeWorker.start),
        ("plugin-bridge", PluginBridgeWorker.start),
    ):
        if await _start_one(name, starter):
            started.append(name)
    if started:
        logger.info("AI Gateway workers started: %s", ", ".join(started))


async def emit_app_started(settings: Settings) -> None:
    from stitch_backend.core.event_bus import event_bus
    event_bus.set_loop(asyncio.get_event_loop())
    await event_bus.emit("app.started", {"port": settings.port})


async def start_opencode_guard_if_enabled() -> None:
    """Auto-start the OpenCode guard watcher when opencode_guard.enabled=true."""
    try:
        from stitch_backend.domains.opencode_guard.service import get_guard_service

        svc = get_guard_service()
        cfg = await svc._load_config()
        if cfg.get("enabled"):
            await svc.start()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("OpenCode guard auto-start skipped: %s", _exc)


async def stop_opencode_guard() -> None:
    try:
        from stitch_backend.domains.opencode_guard.service import get_guard_service

        await get_guard_service().stop()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("OpenCode guard stop failed: %s", _exc)


async def stop_replenishment_service() -> None:
    try:
        from stitch_backend.domains.replenishment.service import (
            get_replenishment_service as _get_replen,
        )
        await _get_replen().stop()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Replenishment stop failed: %s", _exc)


async def stop_plugin_hosts_and_sidecars() -> None:
    # Hosts stop first (pre-set _stopping) so crash monitors don't race the supervisor kill-tree.
    try:
        from stitch_backend.domains.plugin_runtime.sandbox import (
            stop_all_sandbox as _stop_sandbox,
        )

        await _stop_sandbox()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Sandbox plugin shutdown skipped: %s", _exc)
    try:
        from stitch_backend.domains.plugin_runtime import stop_all as _stop_plugins

        await _stop_plugins()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Service plugin shutdown skipped: %s", _exc)
    try:
        from stitch_backend.domains.sidecar import get_supervisor as _get_sidecar_sup

        await _get_sidecar_sup().stop_all()
    except Exception as _exc:  # noqa: BLE001
        logger.warning("Sidecar shutdown skipped: %s", _exc)


async def stop_scheduler_worker() -> None:
    from stitch_backend.domains.scheduler.worker import get_worker
    await get_worker().stop()


async def stop_gateway_workers() -> None:
    try:
        from stitch_backend.domains.ai_gateway.discovery_worker import DiscoveryWorker
        from stitch_backend.domains.ai_gateway.probe_worker import ProbeWorker
        await DiscoveryWorker.stop()
        await ProbeWorker.stop()
        from stitch_backend.domains.ai_gateway.velly_bridge import VellyBridgeWorker

        await VellyBridgeWorker.stop()
        from stitch_backend.domains.ai_gateway.plugin_bridge import PluginBridgeWorker

        await PluginBridgeWorker.stop()
    except Exception:
        pass
    try:
        from stitch_backend.domains.ai_gateway.adapters.configurable import aclose_http_client

        await aclose_http_client()
    except Exception:
        pass


async def emit_app_stopping() -> None:
    from stitch_backend.core.event_bus import event_bus
    await event_bus.emit("app.stopping", {})
