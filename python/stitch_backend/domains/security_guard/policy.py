"""Risk classification for the security guard.

The guard is deliberately not a command firewall for ordinary development work.
It looks for privilege/trust-boundary crossings: remote-code execution,
control-plane mutation, secret exposure, and explicit weakening of security.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class GuardMode(StrEnum):
    OFF = "off"
    MONITOR = "monitor"
    ALARM = "alarm"


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class Decision(StrEnum):
    ALLOW = "allow"
    DEFER = "defer"
    BLOCK = "block"


@dataclass(frozen=True)
class Assessment:
    severity: Severity
    categories: tuple[str, ...]
    reason: str
    decision: Decision
    approval_id: str | None = None


_HOST_TOUCHING_PREFIXES = (
    "open_account_browser", "open_in_browser", "open_url_in_browser",
    "start_kiro_proxy", "stop_kiro_proxy", "execute_task_now",
    "configure_ai_proxy_ide", "restore_ai_proxy_ide_config",
)
_CONTROL_PLANE_COMMANDS = {
    "update_settings", "install_plugin_from_source", "install_local_plugin",
    "install_community_plugin", "sandbox_install_plugin", "sandbox_run_plugin",
    "mcp_write_scenario_file_json", "mcp_upsert_composed_flow",
    "mcp_start_composed_flow_run", "restart_service_plugin",
    "reload_service_plugin", "set_service_plugin_enabled",
    "security_guard_set_mode", "security_guard_update_config", "security_guard_clear_events",
}

_CONTROL_PLANE_MUTATION_COMMANDS = _CONTROL_PLANE_COMMANDS - {"update_settings"}
_DEFERRABLE_CATEGORIES = {
    "control_plane_write",
    "control_plane_mutation",
    "security_weakening",
    "secret_access",
}

_NETWORK_HINT_COMMANDS = {
    "create_provider_endpoint", "update_provider_endpoint", "create_custom_provider",
    "test_proxy", "preview_plugin_release", "download_plugin_release",
}
_SECRET_ACCESS_COMMANDS = {
    "bulk_export_accounts", "export_ai_proxy_accounts_payload", "gateway_export_payload",
    "get_found_key_secret", "get_windsurf_token", "export_app_logs",
}

_REMOTE_EXEC_RE = re.compile(
    r"(?is)(?:curl|wget|iwr|invoke-webrequest)\b[^\n\r|;&]{0,300}[|;&][^\n\r]{0,160}"
    r"(?:\bsh\b|\bbash\b|\bpwsh\b|\bpowershell\b|\bpython\b|\biex\b|invoke-expression)"
    r"|powershell\b[^\n\r]{0,160}(?:-enc\b|-encodedcommand\b)"
    r"|invoke-expression\b|\biex\b[^\n\r]{0,120}(?:curl|iwr|downloadstring)"
)
_CONTROL_PATH_RE = re.compile(
    r"(?i)(?:^|[\/])(?:agents\.md|\.opencode[\/]skills|\.devin[\/]skills|"
    r"\.git[\/]hooks|\.github[\/]workflows|mcp[^\/]*\.json)"
)
_SECURITY_DISABLE_RE = re.compile(
    r"(?i)(auth\.enforce_login|security\.guard\.mode|disable[_ -]?security|turn off security)"
)
_SECRET_KEY_RE = re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|cookie|authorization)")
_URL_RE = re.compile(r"(?i)https?://")


def _flatten_strings(value: Any, out: list[str], depth: int = 0) -> None:
    if depth > 6 or len(out) > 300:
        return
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                out.append(key)
            _flatten_strings(item, out, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _flatten_strings(item, out, depth + 1)


def redact_value(value: Any, depth: int = 0) -> Any:
    """Return a copy of *value* with secret-looking fields removed."""
    if depth > 5:
        return "..."
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_s = str(key)
            if _SECRET_KEY_RE.search(key_s):
                result[key_s] = "***REDACTED***"
            elif key_s.startswith("_caller_"):
                continue
            else:
                result[key_s] = redact_value(item, depth + 1)
        return result
    if isinstance(value, list):
        return [redact_value(item, depth + 1) for item in value[:20]]
    if isinstance(value, str) and len(value) > 500:
        return value[:500] + "..."
    return value


def assess_command(name: str, params: dict[str, Any], mode: GuardMode) -> Assessment:
    strings: list[str] = []
    _flatten_strings(params, strings)
    text = "\n".join(strings)
    categories: list[str] = []
    severity = Severity.LOW
    reasons: list[str] = []

    def raise_to(level: Severity, category: str, reason: str) -> None:
        nonlocal severity
        order = [Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL]
        if order.index(level) > order.index(severity):
            severity = level
        if category not in categories:
            categories.append(category)
        reasons.append(reason)

    if _REMOTE_EXEC_RE.search(text):
        raise_to(Severity.CRITICAL, "remote_code_execution", "download-and-execute shell pattern")
    if name in _SECRET_ACCESS_COMMANDS:
        raise_to(Severity.HIGH, "secret_access", "command reads or exports credential-bearing data")
    if _SECURITY_DISABLE_RE.search(text) and name in {"update_settings", "security_guard_set_mode"}:
        raise_to(Severity.HIGH, "security_weakening", "attempt to change security/auth enforcement")
    if _CONTROL_PATH_RE.search(text):
        raise_to(Severity.HIGH, "control_plane_write", "agent/control-plane path appears in command parameters")
    if name in _CONTROL_PLANE_MUTATION_COMMANDS:
        raise_to(Severity.HIGH, "control_plane_mutation", "command installs or mutates executable control-plane state")
    elif name in _CONTROL_PLANE_COMMANDS or name.startswith("plugin."):
        raise_to(Severity.HIGH, "control_plane_command", "command changes execution/control-plane state")
    elif name.startswith(_HOST_TOUCHING_PREFIXES):
        raise_to(Severity.HIGH, "host_execution", "command starts or controls host processes/browser state")
    elif name in _NETWORK_HINT_COMMANDS or _URL_RE.search(text):
        raise_to(Severity.MEDIUM, "network_egress", "command contains outbound URL/network configuration")

    # Provenance correlation is deliberately hash-only and conservative.  A
    # replayed upstream fragment does not make ordinary work forbidden, but it
    # escalates trust-boundary actions: content produced by a model must not
    # silently become control-plane instructions or credential movement.
    try:
        from stitch_backend.domains.security_guard.provenance import untrusted_content_ledger

        provenance = untrusted_content_ledger.match(text)
    except Exception:
        provenance = None
    if provenance is not None:
        if severity in {Severity.HIGH, Severity.CRITICAL}:
            raise_to(
                Severity.CRITICAL,
                "untrusted_content_replay",
                f"parameters overlap hash-correlated upstream content ({provenance['overlap']} shingles)",
            )
        else:
            raise_to(
                Severity.HIGH,
                "untrusted_content_replay",
                f"parameters overlap hash-correlated upstream content ({provenance['overlap']} shingles)",
            )

    decision = Decision.ALLOW
    if mode == GuardMode.ALARM and severity == Severity.CRITICAL:
        decision = Decision.BLOCK
    elif (
        mode == GuardMode.ALARM
        and severity == Severity.HIGH
        and any(category in _DEFERRABLE_CATEGORIES for category in categories)
    ):
        decision = Decision.DEFER
    return Assessment(
        severity=severity,
        categories=tuple(categories),
        reason="; ".join(dict.fromkeys(reasons)) or "ordinary command",
        decision=decision,
    )


def parse_mode(value: Any) -> GuardMode:
    try:
        return GuardMode(str(value or "monitor").lower())
    except ValueError:
        return GuardMode.MONITOR


def compact_params(params: dict[str, Any]) -> str:
    try:
        return json.dumps(redact_value(params), ensure_ascii=False, sort_keys=True)[:2000]
    except Exception:
        return "{}"
