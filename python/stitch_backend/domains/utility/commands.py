"""Utility command handlers — app metadata, clipboard, browser, API key validation.

These commands replace the legacy utility commands:
    get_app_version, copy_to_clipboard, open_in_browser, open_url_in_browser,
    get_database_path, get_backend_health, check_fireworks_api_key_rust.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

import json
import logging
import os
import subprocess
import sys
import webbrowser
from datetime import UTC
from pathlib import Path

from stitch_backend import __version__
from stitch_backend.core.command_decorator import command
from stitch_backend.core.command_registry import register_command

# ═════════════════════════════════════════════════════════════════════════════
# App metadata
# ═════════════════════════════════════════════════════════════════════════════

@register_command("get_app_version")
async def cmd_get_app_version(params: dict) -> str:
    """Return app version string (plain str)."""
    return __version__


@register_command("get_backend_health")
async def cmd_get_backend_health(params: dict) -> dict:
    return {
        "status": "ok",
        "backend": "python",
        "version": __version__,
    }


@register_command("get_database_path", admin_only=True)
async def cmd_get_database_path(params: dict) -> str:
    """Return database file path as plain string."""
    from stitch_backend.config import get_database_path as _resolve
    return str(_resolve())


# ═════════════════════════════════════════════════════════════════════════════
# Clipboard / Browser / File Manager
# ═════════════════════════════════════════════════════════════════════════════

@register_command("copy_to_clipboard")
async def cmd_copy_to_clipboard(params: dict) -> dict:
    text = params.get("text", "")
    try:
        # Windows
        process = subprocess.Popen(["clip"], stdin=subprocess.PIPE)
        process.communicate(text.encode("utf-16-le"))
        return {"success": True}
    except Exception as e:
        return {"success": False, "error": str(e)}


# chrome://, edge:// and friends are browser-internal schemes with no OS handler,
# so webbrowser/open cannot follow them — the browser binary must be launched.
_CHROMIUM_URL_SCHEMES = {"chrome", "edge", "brave", "vivaldi", "opera"}


def _find_chromium_browser() -> str | None:
    if sys.platform == "win32":
        import winreg

        for hive, subkey in (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"),
        ):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    exe, _ = winreg.QueryValueEx(key, "")
            except OSError:
                continue
            if exe and os.path.exists(exe):
                return str(exe)
        candidates = [
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles%\Chromium\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ]
    elif sys.platform == "darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    else:
        candidates = [
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
        ]
    for candidate in candidates:
        resolved = os.path.expandvars(candidate)
        if os.path.exists(resolved):
            return resolved
    return None


def _chromium_last_used_profile(exe: str) -> str | None:
    name = os.path.basename(exe).lower()
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        vendor = "Microsoft\\Edge" if "msedge" in name else "Google\\Chrome"
        data_dir = os.path.join(local, vendor, "User Data") if local else ""
    elif sys.platform == "darwin":
        vendor = "Microsoft Edge" if "msedge" in name else "Google/Chrome"
        data_dir = os.path.expanduser(f"~/Library/Application Support/{vendor}")
    else:
        vendor = "chromium" if "chromium" in name else "google-chrome"
        data_dir = os.path.expanduser(f"~/.config/{vendor}")

    if not data_dir:
        return None
    try:
        with open(os.path.join(data_dir, "Local State"), encoding="utf-8") as handle:
            return json.load(handle).get("profile", {}).get("last_used") or None
    except (OSError, ValueError):
        return None


def _open_url(url: str) -> None:
    if url.split(":", 1)[0].lower() in _CHROMIUM_URL_SCHEMES:
        # Chrome ignores chrome:// command-line URLs, so only the browser opens.
        exe = _find_chromium_browser()
        if exe is None:
            raise ValueError(f"No Chromium-based browser found to open {url}")
        args = [exe]
        profile = _chromium_last_used_profile(exe)
        if profile:
            args.append(f"--profile-directory={profile}")
        subprocess.Popen(args)
        return
    if not webbrowser.open(url):
        raise ValueError(f"Could not open URL: {url}")


@register_command("open_in_browser")
async def cmd_open_in_browser(params: dict) -> dict:
    url = params.get("url", "")
    if not url:
        return {"success": False, "error": "No URL provided"}
    _open_url(url)
    return {"success": True}


@register_command("open_url_in_browser")
async def cmd_open_url_in_browser(params: dict) -> dict:
    url = params.get("url", "")
    if not url:
        return {"success": False, "error": "No URL provided"}
    _open_url(url)
    return {"success": True}


def _resolve_project_path(raw: str) -> Path:
    from stitch_backend.config import REPO_ROOT

    path = Path(raw)
    if not path.is_absolute():
        path = (REPO_ROOT / path).resolve()
    return path


@register_command("resolve_project_path", readonly=True, admin_only=True)
async def cmd_resolve_project_path(params: dict) -> dict:
    raw = str(params.get("path", "")).strip()
    if not raw:
        return {"path": None}
    path = _resolve_project_path(raw)
    return {"path": str(path) if path.exists() else None}


@register_command("open_in_file_manager", admin_only=True)
async def cmd_open_in_file_manager(params: dict) -> dict:
    raw = str(params.get("path", "")).strip()
    if not raw:
        return {"success": False, "error": "No path provided"}

    path = _resolve_project_path(raw)
    if not path.exists():
        raise ValueError(f"Path does not exist: {path}")

    if sys.platform == "win32":
        subprocess.Popen(["explorer", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])
    return {"success": True}


@register_command("check_fireworks_api_key_rust")
async def cmd_check_fireworks_api_key(params: dict) -> dict:
    api_key = params.get("apiKey", "")
    valid = api_key.startswith("fw_") and len(api_key) > 10
    return {"valid": valid}


# ═════════════════════════════════════════════════════════════════════════════
# Dashboard stats stub
# ═════════════════════════════════════════════════════════════════════════════

@command("get_dashboard_stats", readonly=True)
async def cmd_get_dashboard_stats(db: AsyncSession, params: dict) -> dict:
    """Return basic dashboard statistics."""
    from sqlalchemy import func, select

    from stitch_backend.domains.accounts.models import Account

    total_r = await db.execute(select(func.count(Account.id)))
    active_r = await db.execute(
        select(func.count(Account.id)).where(Account.status == "active")
    )
    total, active = total_r.scalar() or 0, active_r.scalar() or 0

    return {
        "totalAccounts": total,
        "activeAccounts": active,
        "totalProviders": 0,
        "registrationsToday": 0,
    }


# =============================================================================
# Active accounts (replaces stubs)
# =============================================================================

# In-memory tracking of active accounts per provider
_ACTIVE_ACCOUNTS: dict[str, str] = {}


@register_command("get_active_accounts", readonly=True)
async def cmd_get_active_accounts(params: dict) -> dict:
    """Return currently active account per provider."""
    return dict(_ACTIVE_ACCOUNTS)


@register_command("set_active_account")
async def cmd_set_active_account(params: dict) -> dict:
    """Set the active account for a provider.

    On successful activation, increments ``use_count`` and sets
    ``last_used_at`` on the account row so usage statistics are tracked.
    """
    provider = params.get("provider", "")
    account_id = params.get("accountId")
    if provider and account_id:
        _ACTIVE_ACCOUNTS[provider] = str(account_id)
    elif provider and account_id is None:
        _ACTIVE_ACCOUNTS.pop(provider, None)

    # Increment use_count + last_used_at on the account
    if account_id:
        from datetime import datetime

        from sqlalchemy import text

        from stitch_backend.database import run_in_session

        now = datetime.now(UTC).isoformat()

        async def _op(session):
            await session.execute(
                text(
                    "UPDATE accounts SET use_count = use_count + 1, "
                    "last_used_at = :now, updated_at = :now "
                    "WHERE id = :id"
                ),
                {"now": now, "id": str(account_id)},
            )

        try:
            await run_in_session(_op)
        except Exception as e:
            # Don't fail the activation if stats update fails
            logging.getLogger(__name__).warning(
                "set_active_account: stats update failed for %s: %s", account_id, e
            )

    return {"success": True, "provider": provider, "accountId": account_id}


# =============================================================================
# IDE paths (replaces stub)
# =============================================================================

@register_command("get_ide_paths")
async def cmd_get_ide_paths(params: dict) -> dict:
    """Detect installed IDEs and return their paths."""
    import os

    paths: dict[str, str] = {}
    # Common IDE locations
    ide_dirs = {
        "vscode": ["Code", "Visual Studio Code"],
        "cursor": ["Cursor"],
        "windsurf": ["Windsurf", "Codeium"],
        "trae": ["Trae"],
        "kiro": ["Kiro"],
    }

    local_app = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("PROGRAMFILES", "C:\\Program Files")

    for ide_name, dir_names in ide_dirs.items():
        for dn in dir_names:
            for base in [local_app, program_files]:
                if base:
                    candidate = os.path.join(base, dn)
                    if os.path.isdir(candidate):
                        paths[ide_name] = candidate
                        break
            if ide_name in paths:
                break

    return paths


# =============================================================================
# Observability (replaces stubs — backed by app_logs table)
# =============================================================================

@register_command("obs_ingest", admin_only=True)
async def cmd_obs_ingest(params: dict) -> dict:
    """Ingest observability event(s) into app_logs.

    Accepts either a single event (``{"event": {...}}`` or flat params) or
    a batch (``{"events": [{...}, ...]}``).  Single-event calls return the
    created log entry dict (backward compatible).  Batch calls return
    ``{"ingested": N}``.
    """
    from stitch_backend.database import run_in_session
    from stitch_backend.domains.logging.service import LoggingService

    events_raw = params.get("events")
    if isinstance(events_raw, list) and events_raw:
        # Batch mode: ingest all events in a single session.
        async def _batch_op(session):
            svc = LoggingService(session)
            count = 0
            for ev in events_raw:
                if not isinstance(ev, dict):
                    continue
                level = ev.get("level", "info")
                source = ev.get("source") or "observability"
                message = ev.get("message") or ev.get("name") or ""
                details = {
                    k: v
                    for k, v in {
                        "name": ev.get("name"),
                        "subsystem": ev.get("subsystem"),
                        "fields": ev.get("fields"),
                        "error": ev.get("error"),
                        "origin": ev.get("origin"),
                    }.items()
                    if v is not None
                } or None
                await svc.add_log(
                    level=level,
                    source=source,
                    message=message,
                    channel="observability",
                    details=details,
                )
                count += 1
            return {"ingested": count}

        return await run_in_session(_batch_op)

    # Single-event mode (backward compatible).
    event = params.get("event")
    if not isinstance(event, dict):
        event = params

    level = event.get("level", "info")
    source = event.get("source") or "observability"
    message = event.get("message") or event.get("name") or ""
    details = {
        k: v
        for k, v in {
            "name": event.get("name"),
            "subsystem": event.get("subsystem"),
            "fields": event.get("fields"),
            "error": event.get("error"),
            "origin": event.get("origin"),
        }.items()
        if v is not None
    } or None
    return await run_in_session(
        lambda s: LoggingService(s).add_log(
            level=level,
            source=source,
            message=message,
            channel="observability",
            details=details,
        )
    )


@register_command("obs_recent", readonly=True)
async def cmd_obs_recent(params: dict) -> list:
    """Return recent observability events."""
    from stitch_backend.database import run_in_read_session
    from stitch_backend.domains.logging.service import LoggingService

    limit = int(params.get("limit", 50))
    return cast("list[Any]", await cast("Any", run_in_read_session)(
        lambda s: LoggingService(s).query_logs({
            "channels": ["observability"],
            "limit": limit,
        })
    ))


@register_command("obs_timeline", readonly=True)
async def cmd_obs_timeline(params: dict) -> list:
    """Return timeline of observability events."""
    from stitch_backend.database import run_in_read_session
    from stitch_backend.domains.logging.service import LoggingService

    filter_ = params.get("filter", {})
    filter_.setdefault("channels", ["observability", "backend", "app"])
    return cast("list[Any]", await cast("Any", run_in_read_session)(
        lambda s: LoggingService(s).query_logs(filter_)
    ))


# ═════════════════════════════════════════════════════════════════════════════
# App initialization
# ═════════════════════════════════════════════════════════════════════════════

@register_command("initialize_app", readonly=True)
async def cmd_initialize_app(params: dict) -> dict:
    """Return all essential startup data in a single response."""
    import json
    import threading

    from sqlalchemy import func, select, text

    from stitch_backend.database import run_in_read_session
    from stitch_backend.domains.accounts.models import Account
    from stitch_backend.domains.accounts.service import AccountService
    from stitch_backend.domains.background_manager.schemas import (
        BackgroundManagerConfig,
        normalise_background_manager_config,
    )
    from stitch_backend.domains.scheduler.service import get_tasks, task_to_dict
    from stitch_backend.domains.scheduler.worker import get_worker as get_scheduler_worker
    from stitch_backend.domains.settings.service import SettingsService

    try:
        from stitch_backend.domains.registration.service import registration_service
    except ImportError:  # open-core: registration domain is a closed module
        registration_service = None  # type: ignore[assignment]

    async def _op(session):
        # Get settings for this caller only; nested JSON credentials are
        # masked for non-admin bootstrap consumers below.
        settings = await SettingsService(session).get_all(owner_id=params.get("_caller_user_id"))

        # Get accounts and serialize manually
        accounts_list = await AccountService(session).list_accounts(
            owner_id=params.get("_caller_user_id"),
            caller_uid=params.get("_caller_user_id"),
            include_secrets=False,
        )
        accounts = [acc.model_dump(mode="json", by_alias=True) for acc in accounts_list]

        # Get dashboard stats
        total = await session.execute(select(func.count(Account.id)))
        active = await session.execute(
            select(func.count(Account.id)).where(Account.status == "active")
        )
        total_accounts = total.scalar() or 0
        active_accounts_count = active.scalar() or 0

        # Bootstrap must not become a cross-user TOTP export.  Prefer the
        # caller-scoped domain command when available; SPI list_keys() itself
        # is an operator/internal raw store view and intentionally includes
        # every secret.
        try:
            from stitch_backend.core.spi import SPI_TOTP, resolve

            totp_provider = resolve(SPI_TOTP)
            list_visible = getattr(totp_provider, "list_visible_keys", None)
            if list_visible is None:
                totp_keys = []
            else:
                totp_keys = await list_visible(
                    params.get("_caller_user_id"), params.get("_caller_role")
                )
        except Exception:
            # Fail closed: SPI list_keys() is an unscoped raw secret-store export
            # and must never become a bootstrap fallback.
            totp_keys = []
        if params.get("_caller_role") != "admin":
            for key in totp_keys:
                if isinstance(key, dict) and not key.get("mine"):
                    key["secret"] = None

        # Get scheduled tasks
        tasks_list = await get_tasks(session)
        scheduled_tasks = [task_to_dict(t) for t in tasks_list]

        # Get background manager config
        bg_result = await session.execute(
            text("SELECT value FROM settings WHERE key = 'background_manager_config'")
        )
        bg_row = bg_result.first()
        if bg_row and bg_row[0]:
            try:
                bg_value = json.loads(bg_row[0])
                bg_config = normalise_background_manager_config(bg_value)
                background_manager_config = bg_config.model_dump(mode="json", by_alias=True)
            except (json.JSONDecodeError, TypeError):
                background_manager_config = BackgroundManagerConfig.model_validate({}).model_dump(mode="json", by_alias=True)
        else:
            background_manager_config = BackgroundManagerConfig.model_validate({}).model_dump(mode="json", by_alias=True)

        from stitch_backend.domains.settings.commands import redact_settings_for_caller

        return {
            "settings": redact_settings_for_caller(settings, params),
            "accounts": accounts,
            "activeAccounts": dict(_ACTIVE_ACCOUNTS),
            "dashboardStats": {
                "totalAccounts": total_accounts,
                "activeAccounts": active_accounts_count,
                "totalProviders": 0,
                "registrationsToday": 0,
            },
            "totpKeys": totp_keys,
            "scheduledTasks": scheduled_tasks,
            "backgroundManagerConfig": background_manager_config,
            "status": "ok",
        }

    # Run DB operations in session
    result = await run_in_read_session(_op)

    # Get non-DB data (can be done outside session)
    # Proxy status
    proxy_thread = None
    for thread in threading.enumerate():
        if thread.name == "kiro-proxy":
            proxy_thread = thread
            break

    from stitch_backend.domains.kiro_proxy.commands import _get_proxy_port
    port = _get_proxy_port()
    proxy_status = {
        "running": proxy_thread is not None and proxy_thread.is_alive(),
        "port": port,
    }

    # Scheduler status
    scheduler_status = get_scheduler_worker().is_running

    # Registration status and jobs
    jobs = (
        registration_service.list_jobs() if registration_service is not None else []
    )
    running_jobs = [
        j for j in jobs
        if j.get("state") == "running"
    ]
    if running_jobs:
        job = running_jobs[0]
        registration_status = {
            "isRunning": True,
            "success": None,
            "status": "running",
            "provider": job.get("provider"),
            "email": job.get("email"),
            "step": job.get("step"),
            "progress": job.get("progress"),
            "error": None,
            "startedAt": job.get("created_at"),
            "completedAt": None,
        }
    else:
        all_jobs = jobs
        if all_jobs:
            job = all_jobs[0]
            success = job.get("state") == "succeeded"
            registration_status = {
                "isRunning": False,
                "success": success,
                "status": job.get("state"),
                "provider": job.get("provider"),
                "email": job.get("email"),
                "step": job.get("step", "done"),
                "progress": job.get("progress", 100),
                "error": job.get("error"),
                "startedAt": job.get("created_at"),
                "completedAt": job.get("completed_at"),
            }
        else:
            registration_status = {
                "isRunning": False, "success": None, "status": None,
                "provider": None, "email": None, "step": None,
                "progress": None, "error": None,
                "startedAt": None, "completedAt": None,
            }

    registration_jobs = (
        [
            registration_service.to_frontend_dict(
                j,
                caller_user_id=params.get("_caller_user_id"),
                caller_role=params.get("_caller_role"),
            )
            for j in jobs
        ]
        if registration_service is not None
        else []
    )

    # Merge into result
    result["proxyStatus"] = proxy_status
    result["schedulerStatus"] = scheduler_status
    result["registrationStatus"] = registration_status
    result["registrationJobs"] = registration_jobs

    return cast("dict[Any, Any]", result)


# =============================================================================
# Proxy config (replaces stubs — backed by settings table)
# =============================================================================

_PROXY_SECRET_KEYS = {"password", "managementkey", "freemodelapikey"}


def _can_read_proxy_secrets(params: dict) -> bool:
    from stitch_backend.config import get_settings

    if not get_settings().auth_enabled:
        return True
    return params.get("_caller_role") == "admin"


def _mask_proxy_secrets(value, key_name: str = ""):
    if isinstance(value, dict):
        return {
            key: _mask_proxy_secrets(val, str(key))
            for key, val in value.items()
        }
    if isinstance(value, list):
        return [_mask_proxy_secrets(item, key_name) for item in value]
    if isinstance(value, str):
        lowered = key_name.lower()
        if lowered in _PROXY_SECRET_KEYS and value:
            return "[redacted]"
        if lowered == "raw" and value:
            # Legacy raw lines can carry credentials either as URL userinfo or
            # as host:port:user:pass.  They are write-compatibility state, not
            # a read model for non-admin callers.
            return "[redacted]"
        from stitch_backend.domains.security_guard.redaction import scrub_secret_text

        return scrub_secret_text(value)
    return value


@command("get_proxy_config", readonly=True)
async def cmd_get_proxy_config(db: AsyncSession, params: dict) -> dict:
    """Return proxy configuration from settings."""
    import json

    from sqlalchemy import text


    result = await db.execute(
        text("SELECT value FROM settings WHERE key = 'proxy_config'")
    )
    row = result.first()
    if row and row[0]:
        try:
            data = cast("dict[str, Any]", json.loads(row[0]))
            return data if _can_read_proxy_secrets(params) else _mask_proxy_secrets(data)
        except (json.JSONDecodeError, TypeError):
            pass
    return {"enabled": False, "proxyType": "http", "proxies": []}


@command("save_proxy_config", admin_only=True, risk_categories=("control_plane_mutation", "network_egress"), approval_class="once")
async def cmd_save_proxy_config(db: AsyncSession, params: dict) -> None:
    """Persist proxy configuration to settings."""
    import json

    from sqlalchemy import text

    config_json = json.dumps(params)

    await db.execute(
        text(
            "INSERT INTO settings (key, value) VALUES ('proxy_config', :v) "
            "ON CONFLICT(key) DO UPDATE SET value = :v"
        ),
        {"v": config_json},
    )


def _strip_routing_strategy(payload: dict) -> dict:
    """Drop the deprecated routingStrategy knob; rotation_strategy is authoritative."""
    cleaned = {k: v for k, v in payload.items() if k != "routingStrategy"}
    inner = cleaned.get("settings")
    if isinstance(inner, dict):
        cleaned["settings"] = {k: v for k, v in inner.items() if k != "routingStrategy"}
    return cleaned


@command("get_proxy_settings", readonly=True)
async def cmd_get_proxy_settings(db: AsyncSession, params: dict) -> dict:
    """Return AI proxy settings from settings table."""
    import json

    from sqlalchemy import text


    result = await db.execute(
        text("SELECT value FROM settings WHERE key = 'proxy_settings'")
    )
    row = result.first()
    if row and row[0]:
        try:
            data = json.loads(row[0])
            if isinstance(data, dict):
                stripped = cast("dict[str, Any]", _strip_routing_strategy(data))
                return stripped if _can_read_proxy_secrets(params) else _mask_proxy_secrets(stripped)
        except (json.JSONDecodeError, TypeError):
            pass
    return {
        "appMode": "disabled",
        "proxyPort": 0,
        "autoStart": False,
        "managementKey": "",
    }


@command("update_proxy_settings", admin_only=True, risk_categories=("control_plane_mutation", "network_egress"), approval_class="once")
async def cmd_update_proxy_settings(db: AsyncSession, params: dict) -> None:
    """Persist AI proxy settings to settings table."""
    import json

    from sqlalchemy import text

    settings_json = json.dumps(_strip_routing_strategy(params))

    await db.execute(
        text(
            "INSERT INTO settings (key, value) VALUES ('proxy_settings', :v) "
            "ON CONFLICT(key) DO UPDATE SET value = :v"
        ),
        {"v": settings_json},
    )


# =============================================================================
# Proxy debug logs (replaces stubs — backed by app_logs table)
# =============================================================================

@command("get_proxy_debug_logs", readonly=True)
async def cmd_get_proxy_debug_logs(db: AsyncSession, params: dict) -> list:
    """Return proxy debug logs from app_logs table."""
    from stitch_backend.domains.logging.service import LoggingService

    limit = int(params.get("limit", 100))
    result = await LoggingService(db).query_logs({
        "channels": ["proxy"],
        "limit": limit,
    })
    return cast("list[Any]", cast("dict[Any, Any]", result).get("logs", []))


@command("clear_proxy_debug_logs", admin_only=True, risk_categories=("control_plane_mutation",), approval_class="once")
async def cmd_clear_proxy_debug_logs(db: AsyncSession, params: dict) -> int:
    """Clear proxy debug logs from app_logs table."""
    from stitch_backend.domains.logging.service import LoggingService

    return await LoggingService(db).clear_logs()


@command("get_request_history", readonly=True)
async def cmd_get_request_history(db: AsyncSession, params: dict) -> dict:
    """Return per-request traces: model → target → credential → latency → failover."""
    from stitch_backend.domains.ai_proxy.request_trace import get_request_trace_store

    limit = int(params.get("limit", 50))
    items = get_request_trace_store().list(limit=limit)
    return {"items": items, "total": len(items)}


@command("clear_request_history", admin_only=True, risk_categories=("control_plane_mutation",), approval_class="once")
async def cmd_clear_request_history(db: AsyncSession, params: dict) -> int:
    """Clear the per-request trace buffer."""
    from stitch_backend.domains.ai_proxy.request_trace import get_request_trace_store

    return get_request_trace_store().clear()
