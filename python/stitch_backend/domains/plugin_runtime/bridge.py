"""Thin bridge for namespaced plugin commands + ``list_service_plugins``.

The dispatcher routes ``plugin.{id}.{cmd}`` names here BEFORE looking them
up in the command registry (no dynamic re-registration — avoids the
overwrite-warning spam in :func:`command_registry.register_command`).
The bridge resolves the host from the plugin_runtime registry, checks
entitlements, and calls the host's RPC client.

Error mapping:
  - Unknown plugin (no host)        → 404
  - Caller not entitled             → 403
  - RPC timeout (``PluginCallTimeout``) → 504
  - RPC call error / not running    → 400
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

from fastapi import HTTPException, status

# Imported for its side effect: registers ``get_service_plugin_health``
# (todo 25) when the dispatcher imports this bridge at startup.
import stitch_backend.domains.plugin_runtime.monitoring  # noqa: F401,E402
from stitch_backend.core.command_registry import register_command
from stitch_backend.domains.plugin_runtime import (
    all_hosts,
    get_host,
    get_manifest,
)
from stitch_backend.domains.plugin_runtime.host import SUPPORTED_CAPABILITIES
from stitch_backend.domains.plugin_runtime.identity import plugin_forward_params
from stitch_backend.domains.plugin_runtime.runtime_state import (
    is_plugin_disabled,
    set_plugin_disabled,
)

logger = logging.getLogger(__name__)

_PLUGIN_PREFIX = "plugin."
# Plugin id charset: [A-Za-z0-9_-], no dots (matches manifest._PLUGIN_ID_RE).
_PLUGIN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def _declared_commands(manifest: Any) -> set[str]:
    """User-dispatchable command names declared by a plugin manifest.

    ``contributions.commands`` is the authorization surface for direct
    ``plugin.{id}.{cmd}`` calls.  SPI-only or host-internal command names are
    deliberately omitted there by plugin authors and must not become callable
    through the generic HTTP namespace merely because the child implements
    them.
    """
    contributions = getattr(manifest, "contributions", None) or {}
    commands = contributions.get("commands", []) if isinstance(contributions, dict) else []
    return {
        entry["name"]
        for entry in commands
        if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"]
    }


def parse_plugin_command(name: str) -> tuple[str, str] | None:
    """Parse ``plugin.{id}.{cmd}`` → ``(id, cmd)`` or ``None``.

    The id is the segment between the first and second dots and must
    match the manifest id charset ``[A-Za-z0-9_-]`` (no dots).  The
    command is everything after the second dot and may itself contain
    dots (e.g. ``plugin.echo.sub.ping`` → id=``echo``, cmd=``sub.ping``).
    """
    if not name.startswith(_PLUGIN_PREFIX):
        return None
    rest = name[len(_PLUGIN_PREFIX):]
    dot = rest.find(".")
    if dot < 0:
        return None
    plugin_id = rest[:dot]
    cmd = rest[dot + 1:]
    if not plugin_id or not _PLUGIN_ID_RE.match(plugin_id) or not cmd:
        return None
    return plugin_id, cmd


async def call_plugin_command(name: str, body: dict[str, Any]) -> Any:
    """Resolve and execute a namespaced plugin command.

    Raises :class:`fastapi.HTTPException` on:
      - 404: unknown plugin (no host in registry) or malformed name
      - 403: caller not entitled to the plugin
      - 504: RPC timeout
      - 400: RPC call error or plugin not running

    Sandbox shadowing: when the caller is an authenticated user who owns a
    sandbox host for ``plugin_id``, the call routes to the sandbox host
    INSTEAD of the global host.  The owner bypasses the entitlement gate
    (their dev artifact).  Non-owners never see someone else's sandbox —
    the sandbox lookup is keyed by ``caller_user_id``.
    """
    from autoreg.plugin.rpc import RpcCallError
    from stitch_backend.domains.plugin_runtime.host import (
        PluginCallTimeout,
        PluginNotRunning,
    )

    parsed = parse_plugin_command(name)
    if parsed is None:
        raise HTTPException(
            status_code=404, detail=f"Unknown plugin command: '{name}'"
        )
    plugin_id, cmd = parsed

    caller_user_id = body.get("_caller_user_id")
    caller_role = body.get("_caller_role")

    # ── Sandbox shadowing (owner-only) ───────────────────────────────────
    # When the caller owns a sandbox host for this plugin id, route there
    # INSTEAD of the global host.  The owner bypasses the entitlement gate
    # (it's their dev artifact).  Non-owners fall through to the global
    # path and never see the sandbox host.
    host = None
    sandbox_manifest = None
    is_sandbox_host = False
    if caller_user_id is not None:
        from stitch_backend.domains.plugin_runtime.sandbox import (
            ensure_sandbox_host,
            get_sandbox_manifest,
        )
        host = await ensure_sandbox_host(caller_user_id, plugin_id)
        if host is not None:
            is_sandbox_host = True
            sandbox_manifest = get_sandbox_manifest(caller_user_id, plugin_id)

    if host is None:
        # ── Global path (unchanged) ───────────────────────────────────────
        host = get_host(plugin_id)
        if host is None:
            raise HTTPException(
                status_code=404, detail=f"Unknown plugin: {plugin_id}"
            )

        # Entitlement check — uses _caller_user_id / _caller_role injected
        # by the dispatcher's auth block.  Lazy import so test patches on
        # the entitlements module take effect at call time.
        from stitch_backend.domains.plugin_distribution.entitlements import (
            get_effective_entitlements,
            is_entitled_to,
        )

        entitlements = await get_effective_entitlements(caller_user_id, caller_role)
        if not is_entitled_to(plugin_id, entitlements):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Not entitled to plugin: {plugin_id}",
            )

    # Strip internal dispatcher keys, then forward caller identity so
    # plugins can scope rows by owner (parallel to totp_dual / mail_dual).
    params = plugin_forward_params(body)

    # Host-served metrics: short-circuit before the RPC call so the
    # child process is not touched (the host tracks counters around
    # call()).  Entitlement still applies — only entitled callers see
    # plugin metrics.  The shape is fixed by the runtime contract.
    # For sandbox hosts, the owner already bypassed the entitlement gate
    # above, so metrics are served directly.
    if cmd == "metrics":
        return host.get_metrics()

    # Direct plugin.* invocation is limited to the manifest's declared user
    # command surface.  Child processes may implement additional host/SPI
    # methods (for example mail sync/wait_otp), but those are not user-
    # dispatchable merely because the RPC transport can reach them.
    manifest = sandbox_manifest if is_sandbox_host else get_manifest(plugin_id)
    if manifest is None or cmd not in _declared_commands(manifest):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Plugin '{plugin_id}' command '{cmd}' is not declared in contributions.commands",
        )

    try:
        return await host.call(cmd, params)
    except PluginCallTimeout:
        logger.warning("Plugin '%s' command '%s' timed out", plugin_id, cmd)
        raise HTTPException(
            status_code=504,
            detail=f"Plugin '{plugin_id}' command '{cmd}' timed out",
        ) from None
    except PluginNotRunning:
        raise HTTPException(
            status_code=400,
            detail=f"Plugin '{plugin_id}' is not running",
        ) from None
    except RpcCallError as exc:
        logger.warning("Plugin '%s' command '%s' error: %s", plugin_id, cmd, exc)
        data = getattr(exc, "data", None)
        kind = data.get("kind") if isinstance(data, dict) else None
        dev_mode = os.environ.get("STITCH_DEV_MODE", "").strip().lower()
        tb = (
            data.get("traceback")
            if isinstance(data, dict) and dev_mode in ("1", "true", "yes", "on")
            else None
        )
        detail = {
            "detail": f"Plugin '{plugin_id}' error: {exc}",
            "kind": kind,
            "traceback": tb,
        }
        raise HTTPException(
            status_code=400,
            detail=detail,
        ) from exc


@register_command("list_service_plugins", readonly=True)
async def _list_service_plugins(params: dict[str, Any]) -> list[dict[str, Any]]:
    """List installed service plugins with manifest metadata.

    Returns a list of ``{id, version, status, ui, i18n, commands}`` for
    each registered service-plugin host.  ``status`` comes from the
    host/supervisor; ``ui``/``i18n``/``commands`` come from the
    manifest's ``contributions`` field.
    """
    result: list[dict[str, Any]] = []
    for host in all_hosts():
        manifest = get_manifest(host.plugin_id)
        contributions = manifest.contributions if manifest else {}
        result.append({
            "id": host.plugin_id,
            "version": manifest.version if manifest else "0.0.0",
            "enabled": not is_plugin_disabled(host.plugin_id),
            "status": host.status(),
            "ui": contributions.get("ui", {}),
            "i18n": contributions.get("i18n", {}),
            "commands": contributions.get("commands", []),
            "source": host.source,
            # Capability negotiation (additive field): the plugin's
            # declared capabilities + the host's supported list, so the
            # frontend can gate UI on what the runtime actually offers.
            "capabilities": host.capabilities,
            "granted_capabilities": sorted(host.granted_capabilities),
            "supported": list(SUPPORTED_CAPABILITIES),
        })
    return result


@register_command("restart_service_plugin", admin_only=True, risk_categories=("control_plane_mutation", "execution"), approval_class="once")
async def _restart_service_plugin(params: dict[str, Any]) -> dict[str, Any]:
    """Restart a service-plugin host (admin-only).

    Stops the host (graceful RPC shutdown + kill-tree) then starts it
    again.  Returns ``{id, enabled, status}`` — the same shape as
    ``set_service_plugin_enabled``.

    A DISABLED plugin is never resurrected: the persisted disabled flag
    wins over the restart request.  Defensively stops the host when it is
    somehow alive (restart-of-disabled used to actually start the host
    while the flag stayed set — state corruption).
    """
    plugin_id = params.get("plugin_id")
    if not isinstance(plugin_id, str) or not _PLUGIN_ID_RE.match(plugin_id):
        raise HTTPException(
            status_code=400, detail="plugin_id is required and must be valid"
        )
    host = get_host(plugin_id)
    if host is None:
        raise HTTPException(
            status_code=404, detail=f"Unknown plugin: {plugin_id}"
        )
    if is_plugin_disabled(plugin_id):
        if host.rpc.is_alive:
            await host.stop()
        return {"id": plugin_id, "enabled": False, "status": host.status()}
    result = await host.restart()
    return {"id": plugin_id, "enabled": True, "status": result}


@register_command("reload_service_plugin", admin_only=True, risk_categories=("control_plane_mutation", "execution"), approval_class="once")
async def _reload_service_plugin(params: dict[str, Any]) -> dict[str, Any]:
    """Reload a service-plugin host from disk (admin-only).

    Re-reads ``plugin.json`` and swaps the host, unlike
    ``restart_service_plugin`` which only restarts the existing process.
    """
    plugin_id = params.get("plugin_id")
    if not isinstance(plugin_id, str) or not _PLUGIN_ID_RE.match(plugin_id):
        raise HTTPException(
            status_code=400, detail="plugin_id is required and must be valid"
        )
    from stitch_backend.domains.plugin_runtime import reload_service_plugin

    result = await reload_service_plugin(plugin_id)
    if not result.ok:
        status_code = 404 if result.error_kind == "unknown_plugin" else 400
        raise HTTPException(status_code=status_code, detail=result.error)
    return result.status or {}


@register_command("set_service_plugin_enabled", admin_only=True, risk_categories=("control_plane_mutation",), approval_class="once")
async def _set_service_plugin_enabled(params: dict[str, Any]) -> dict[str, Any]:
    """Enable/disable a service-plugin host without uninstalling (admin-only).

    Disable stops the host and persists the plugin id in the disabled set
    (discovery skips autostart on subsequent boots); enable clears the flag
    and starts the host again.  Package, data dir and credentials survive
    both directions.  Returns ``{id, enabled, status}``.
    """
    plugin_id = params.get("plugin_id")
    if not isinstance(plugin_id, str) or not _PLUGIN_ID_RE.match(plugin_id):
        raise HTTPException(
            status_code=400, detail="plugin_id is required and must be valid"
        )
    enabled = params.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(
            status_code=400, detail="enabled must be a boolean"
        )
    host = get_host(plugin_id)
    if host is None:
        raise HTTPException(
            status_code=404, detail=f"Unknown plugin: {plugin_id}"
        )

    set_plugin_disabled(plugin_id, not enabled)
    if enabled:
        host._stopping = False  # start() no-ops while the stop flag is set
        result = await host.start()
        if result.get("status") == "running":
            manifest = get_manifest(plugin_id)
            if manifest is not None:
                try:
                    from stitch_backend.domains.plugin_runtime.spi_bridge import (
                        register_plugin_spi,
                    )
                    register_plugin_spi(host, manifest)
                except Exception as exc:  # noqa: BLE001 — never fail enable on SPI
                    logger.warning(
                        "Plugin %s: SPI registration failed: %s", plugin_id, exc
                    )
    else:
        await host.stop()
        try:
            from stitch_backend.domains.plugin_runtime.spi_bridge import (
                unregister_plugin_spi,
            )
            unregister_plugin_spi(host)
        except Exception as exc:  # noqa: BLE001 — best-effort cleanup
            logger.warning(
                "Plugin %s: SPI unregister failed: %s", plugin_id, exc
            )
    return {"id": plugin_id, "enabled": enabled, "status": host.status()}


@register_command("get_service_plugin_logs", readonly=True, admin_only=True)
async def _get_service_plugin_logs(params: dict[str, Any]) -> list[str]:
    """Return the last N lines from a plugin host's stderr ring buffer.

    Admin-only, readonly.  Returns ``[]`` when the host has not captured
    any stderr output (not started, child wrote nothing, or ring buffer
    empty).
    """
    plugin_id = params.get("plugin_id")
    if not isinstance(plugin_id, str) or not _PLUGIN_ID_RE.match(plugin_id):
        raise HTTPException(
            status_code=400, detail="plugin_id is required and must be valid"
        )
    host = get_host(plugin_id)
    if host is None:
        raise HTTPException(
            status_code=404, detail=f"Unknown plugin: {plugin_id}"
        )
    lines = params.get("lines", 100)
    if not isinstance(lines, int) or lines < 0:
        lines = 100
    return host.get_logs(lines)
