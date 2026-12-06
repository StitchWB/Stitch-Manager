"""Host-advertised capabilities + tolerant parsing of plugin-declared ones."""

from __future__ import annotations

import logging
from typing import Any

from autoreg.plugin.childenv import HOST_ENV as HOST_ENV
from autoreg.plugin.childenv import host_env_snapshot as host_env_snapshot
from autoreg.plugin.manifest import (
    CAP_NETWORK_OUTBOUND,
    CAP_PLUGIN_INVOKE,
    CAP_SECRETS_READ,
    CAP_SECRETS_WRITE,
    LEGACY_DEFAULT_SERVICE_CAPABILITIES,
)

logger = logging.getLogger(__name__)



SUPPORTED_CAPABILITIES: list[str] = [
    "reverse_rpc", "caller_identity", "structured_logging", "plugin_rpc",
    "host_driver", "host_env",
]

HOST_DRIVER = "host_driver"


# Exact reverse-RPC method -> manifest host-power requirement.  This is the
# actual host-mediated surface today; browser control and mail access are not
# brokered by the host, so no pretend capability is defined for them.
REVERSE_RPC_CAPABILITY: dict[str, str] = {
    "host.secrets.get": CAP_SECRETS_READ,
    "host.secrets.list": CAP_SECRETS_READ,
    "host.secrets.set": CAP_SECRETS_WRITE,
    "host.secrets.delete": CAP_SECRETS_WRITE,
    "engine.oauth.start_pkce_flow": CAP_NETWORK_OUTBOUND,
    "engine.oauth.start_device_flow": CAP_NETWORK_OUTBOUND,
    "engine.oauth.exchange_code": CAP_NETWORK_OUTBOUND,
    "plugin.call_plugin": CAP_PLUGIN_INVOKE,
}


def effective_service_capabilities(declared: list[str] | tuple[str, ...] | set[str]) -> set[str]:
    """Manifest grants plus the backward-compatible benign baseline.

    Plugin-private storage is part of the v2 service-plugin baseline; denying it
    to old plugins would break benign functionality without creating a real OS
    boundary.  Dangerous powers are never added implicitly.
    """
    return set(declared) | set(LEGACY_DEFAULT_SERVICE_CAPABILITIES)


def reverse_rpc_capability_denial(
    method: str,
    granted: set[str] | frozenset[str],
    *,
    plugin_id: str,
) -> str | None:
    """Return a clear denial message when *method* is not capability-granted."""
    required = REVERSE_RPC_CAPABILITY.get(method)
    if required is not None and required in granted:
        return None
    if required is None:
        return (
            f"capability denied for plugin '{plugin_id}': reverse-RPC method "
            f"'{method}' has no host capability mapping"
        )
    return (
        f"capability denied for plugin '{plugin_id}': reverse-RPC method "
        f"'{method}' requires manifest capability '{required}'"
    )


def make_reverse_rpc_capability_guard(
    plugin_id: str,
    declared: list[str] | tuple[str, ...] | set[str] | frozenset[str],
) -> Any:
    """Build the sync guard installed on RpcPluginClient's reverse-RPC broker."""
    granted = effective_service_capabilities(set(declared))

    def _guard(method: str) -> str | None:
        return reverse_rpc_capability_denial(method, granted, plugin_id=plugin_id)

    return _guard


def host_driver_eligible(capabilities: list[str], source: str) -> bool:
    """True when a manifest may claim the host_driver trust class.

    Community/sandbox sources are never eligible: the capability is
    stripped at discovery regardless of what the manifest declares.
    """
    return source in ("local", "cache") and HOST_DRIVER in capabilities


def parse_capabilities(init_result: Any) -> list[str]:
    """Extract the ``capabilities`` list from a plugin.init result.

    Tolerant contract:
      - Missing key / None / non-list value → ``[]`` (backward compat
        with plugins that predate the capability handshake).
      - Non-string entries are dropped (defensive — the contract is
        ``list[str]``).
      - Unknown capability strings (not in :data:`SUPPORTED_CAPABILITIES`)
        are logged at WARNING and kept verbatim — the host never
        silently drops a declared capability.
    """
    if not isinstance(init_result, dict):
        return []
    raw = init_result.get("capabilities")
    if not isinstance(raw, list):
        return []
    known = set(SUPPORTED_CAPABILITIES)
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item:
            continue
        if item not in known:
            logger.warning(
                "[Plugin] init result declares unknown capability %r "
                "(kept for observability)", item,
            )
        out.append(item)
    return out
