"""Risk classification for the security guard.

The guard is deliberately not a command firewall for ordinary development work.
It looks for privilege/trust-boundary crossings: remote-code execution,
control-plane mutation, secret exposure, and explicit weakening of security.
"""

from __future__ import annotations

import base64
import binascii
import importlib
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from stitch_backend.domains.settings.security_keys import settings_contain_security_control_key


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
    # update_settings is deliberately absent: settings risk is dynamic and
    # depends on whether the patch touches security-control keys.
    "install_plugin_from_source", "install_local_plugin", "install_marketplace_plugin",
    "install_community_plugin", "uninstall_local_plugin", "uninstall_marketplace_plugin",
    "uninstall_community_plugin", "sandbox_install", "sandbox_restart", "sandbox_uninstall",
    "mcp_write_scenario_file_json", "mcp_upsert_composed_flow",
    "mcp_start_composed_flow_run", "restart_service_plugin",
    "reload_service_plugin", "set_service_plugin_enabled",
    "model_sync_apply", "model_sync_restore", "model_sync_opencode_credential_repair",
    "patch_machine_id", "write_sso_cache",
    "security_guard_set_mode", "security_guard_update_config", "security_guard_clear_events",
    "holone_config_update", "compression_config_update", "auth_policy_update", "auth_permission_update",
    "auth_user_create", "auth_user_update_role", "auth_user_delete",
    "dist_issue_code", "dist_revoke_code", "dist_audience_set", "dist_audience_reset",
    "partner_channel_create", "partner_channel_update", "partner_channel_delete",
    "api_keys_set", "profile_fingerprint_generate", "profile_fingerprint_delete",
    "profile_settings_save", "profile_settings_delete", "profile_alias_rename",
    "profile_bundle_export", "profile_bundle_import",
}

# Kept as a fallback for synthetic direct-REST actions and for tests that do
# not bootstrap the registry.  Normal classification prefers declarative
# registration metadata; this list must not drift into nonexistent commands.
_CONTROL_PLANE_MUTATION_COMMANDS = set(_CONTROL_PLANE_COMMANDS)
_DEFERRABLE_CATEGORIES = {
    "control_plane_write",
    "control_plane_mutation",
    "control_plane_command",
    "security_weakening",
    "secret_access",
    "execution",
    "host_execution",
    "obfuscated_payload",
    "input_scan_truncated",
}

_NETWORK_HINT_COMMANDS = {
    "create_provider_endpoint", "update_provider_endpoint", "create_custom_provider",
    "test_proxy", "preview_plugin_release", "download_plugin_release",
}
_SECRET_ACCESS_COMMANDS = {
    "bulk_export_accounts", "export_ai_proxy_accounts_payload", "gateway_export_payload",
    "get_found_key_secret", "get_windsurf_token", "export_app_logs",
    "reveal_account_secrets",
    "get_local_chat_token", "proxy_keys_create", "proxy_keys_revoke", "api_keys_get",
    "api_keys_set", "profile_bundle_export",
}
# Generic listings are safe in their default redacted form, but their explicit
# secret-bearing projection crosses the same trust boundary as an export.
_SECRET_BEARING_LISTING_COMMANDS = {"list_accounts", "get_accounts"}

_REMOTE_EXEC_RE = re.compile(
    r"(?is)(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|certutil|bitsadmin)\b[^\n\r|;&]{0,300}[|;&][^\n\r]{0,160}"
    r"(?:sh|\bbash|\bpwsh|\bpowershell|\bpython|\biex|invoke-expression)"
    r"|powershell\b[^\n\r]{0,160}(?:-enc|-encodedcommand\b)"
    r"|invoke-expression|iex[^\n\r]{0,120}(?:curl|wget|iwr|irm|downloadstring|invoke-restmethod)"
)
_CONTROL_PATH_RE = re.compile(
    r"(?i)(?:^|[\/])(?:agents\.md|\.opencode[\/]skills|\.devin[\/]skills|"
    r"\.git[\/]hooks|\.github[\/]workflows|mcp[^\/]*\.json)"
)
_SECURITY_DISABLE_RE = re.compile(
    r"(?i)(auth\.enforce_login|security\.guard\.mode|disable[_ -]?security|turn off security)"
)



def _normalize_declared_risk_category(value: str) -> str:
    """Normalize manifest risk spellings (snake/camel/kebab) for comparison."""
    first = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", value.strip())
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", first)
    return re.sub(r"_+", "_", snake.replace("-", "_").replace(" ", "_").lower())


# Canonical high-risk families for explicit plugin declarations.  Aliases map
# onto existing deferrable categories so exact one-shot approval semantics do
# not depend on which spelling a manifest used.  Lifecycle/install declarations
# are control-plane mutations because they install, start, stop, or replace
# executable state rather than merely mutating plugin-local rows.
_PLUGIN_HIGH_RISK_CATEGORY_ALIASES = {
    "execution": "execution",
    "remote_execution": "execution",
    "remote_code_execution": "execution",
    "code_execution": "execution",
    "host_execution": "host_execution",
    "process_execution": "host_execution",
    "secret_access": "secret_access",
    "secrets_access": "secret_access",
    "credential_access": "secret_access",
    "security_weakening": "security_weakening",
    "security_control": "security_weakening",
    "control_plane_mutation": "control_plane_mutation",
    "host_mutation": "control_plane_mutation",
    "host_control_plane_mutation": "control_plane_mutation",
    "control_plane_write": "control_plane_write",
    "control_plane_command": "control_plane_command",
    "file_write": "control_plane_write",
    "filesystem_write": "control_plane_write",
    "arbitrary_file_write": "control_plane_write",
    "install": "control_plane_mutation",
    "installation": "control_plane_mutation",
    "plugin_install": "control_plane_mutation",
    "lifecycle": "control_plane_mutation",
    "plugin_lifecycle": "control_plane_mutation",
    "process_lifecycle": "control_plane_mutation",
    "privilege_escalation": "control_plane_mutation",
    "persistence": "control_plane_mutation",
    "sandbox_escape": "execution",
}
_PLUGIN_MEDIUM_RISK_CATEGORY_ALIASES = {
    "network_egress": "network_egress",
    "plugin_data_mutation": "plugin_data_mutation",
    "data_mutation": "plugin_data_mutation",
}
_SECRET_KEY_RE = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|cookie|authorization|"
    r"credential|private[_-]?key|service[_-]?account|session[_-]?id|sessiondata|auth|"
    r"(?:^|[_-])keys?$)"
)
_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{12,}")
_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
_COOKIE_PAIR_SECRET_RE = re.compile(
    r"(?i)(?:sid|ssid|hsid|apisid|sapisid|session|sessionid|auth|token)=([^;\s]{8,})"
)
_URL_RE = re.compile(r"(?i)https?://")
_BASE64_TOKEN_RE = re.compile(r"[A-Za-z0-9+/_-]{48,}={0,2}")
_ENCODED_SUSPICIOUS_RE = re.compile(
    r"(?i)(curl|wget|powershell|cmd\.exe|/bin/(?:sh|bash)|agents\.md|\.opencode|"
    r"\.devin|private key|api[_-]?key|secret|token|credential|mcp[^\s]*\.json)"
)
_OPERATIONAL_KEY_RE = re.compile(
    r"(?i)(script|command|path|content|url|settings|args|env|config|payload|code|file|binary|cwd)"
)
_MAX_SCAN_STRINGS = 1000
_MAX_SCAN_DEPTH = 8


def _flatten_strings(value: Any, out: list[str], depth: int = 0, truncated: list[bool] | None = None) -> None:
    """Collect scan strings with security-significant keys first.

    Caps are a resource bound, not a correctness boundary.  Callers receive a
    truncation signal and can treat capped high-risk input as suspicious instead
    of silently trusting whatever happened to appear first in attacker-controlled
    JSON insertion order.
    """
    if truncated is None:
        truncated = [False]
    if depth > _MAX_SCAN_DEPTH or len(out) >= _MAX_SCAN_STRINGS:
        truncated[0] = True
        return
    if isinstance(value, str):
        out.append(value)
        # Nested configuration is often serialized as a JSON string inside the
        # outer command payload.  Decode one structural layer when it really is
        # JSON so unicode escapes/objects cannot hide operational strings from
        # the scanner merely by being serialized twice.
        stripped = value.strip()
        if len(stripped) < 100_000 and stripped.startswith(("{", "[")):
            try:
                import json

                nested = json.loads(stripped)
            except (ValueError, TypeError):
                nested = None
            if isinstance(nested, (dict, list)):
                _flatten_strings(nested, out, depth + 1, truncated)
    elif isinstance(value, dict):
        def priority(item: tuple[Any, Any]) -> tuple[int, str]:
            key = str(item[0])
            return (0 if _OPERATIONAL_KEY_RE.search(key) else 1, key)

        for key, item in sorted(value.items(), key=priority):
            if isinstance(key, str):
                out.append(key)
            _flatten_strings(item, out, depth + 1, truncated)
            if len(out) >= _MAX_SCAN_STRINGS:
                truncated[0] = True
                return
    elif isinstance(value, (list, tuple)):
        for item in value:
            _flatten_strings(item, out, depth + 1, truncated)
            if len(out) >= _MAX_SCAN_STRINGS:
                truncated[0] = True
                return


def _collect_operational_strings(value: Any, out: list[str], depth: int = 0) -> None:
    if depth > _MAX_SCAN_DEPTH or len(out) >= _MAX_SCAN_STRINGS:
        return
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            operational = isinstance(key, str) and bool(_OPERATIONAL_KEY_RE.search(key))
            if operational and isinstance(key, str):
                out.append(key)
            if operational:
                _collect_operational_strings(item, out, depth + 1)
            elif isinstance(item, (dict, list, tuple)):
                _collect_operational_strings(item, out, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_operational_strings(item, out, depth + 1)


def _encoded_payload_hit(strings: list[str]) -> bool:
    """Detect suspicious plaintext hidden in base64/base64url blobs.

    Base64 itself is common and benign, so this is not a blanket encoding
    detector. It only fires when a blob decodes to mostly printable text
    containing execution, control-plane or credential markers. Tokens embedded
    in surrounding text are considered, with bounded input size as a resource
    control rather than a silent security boundary.
    """
    for raw in strings:
        compact = "".join(raw.split())
        tokens = [compact] if len(compact) <= 8192 else []
        tokens.extend(match.group(0) for match in _BASE64_TOKEN_RE.finditer(raw[:20000]))
        for token in dict.fromkeys(tokens):
            if len(token) < 48 or len(token) > 8192:
                continue
            normalized = token.replace("-", "+").replace("_", "/")
            normalized += "=" * (-len(normalized) % 4)
            try:
                decoded = base64.b64decode(normalized, validate=True)
            except (binascii.Error, ValueError):
                continue
            if not decoded:
                continue
            printable = sum(1 for byte in decoded if byte in (9, 10, 13) or 32 <= byte < 127)
            if printable / len(decoded) < 0.85:
                continue
            try:
                text = decoded.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if _ENCODED_SUSPICIOUS_RE.search(text):
                return True
    return False

def _redact_secret_strings(text: str) -> str:
    """Redact credential material embedded inside otherwise ordinary strings."""
    value = _PRIVATE_KEY_BLOCK_RE.sub("***REDACTED_PRIVATE_KEY***", text)
    value = _BEARER_RE.sub("Bearer ***REDACTED***", value)
    value = _COOKIE_PAIR_SECRET_RE.sub(lambda match: match.group(0).split("=", 1)[0] + "=***REDACTED***", value)
    return value


def redact_value(value: Any, depth: int = 0, string_limit: int | None = 500) -> Any:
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
                result[key_s] = redact_value(item, depth + 1, string_limit)
        return result
    if isinstance(value, list):
        return [redact_value(item, depth + 1, string_limit) for item in value[:20]]
    if isinstance(value, str):
        scrubbed = _redact_secret_strings(value)
        if string_limit is not None and len(scrubbed) > string_limit:
            return scrubbed[:string_limit] + "..."
        return scrubbed
    return value




#: Dispatcher dual-route tables.  These are legacy HTTP spellings for the
#: same plugin command; policy classification must use the canonical
#: ``plugin.<id>.<command>`` identity so the alias cannot bypass manifest
#: risk/readonly classification.  TOTP is deliberately absent: its builtins
#: remain registered commands with richer core metadata, and its plugin
#: routing is handler-wrapped rather than dispatcher-routed.
_DUAL_ROUTE_TABLES = (
    (
        "stitch_backend.domains.plugin_runtime.sheets_dual",
        "SHEETS_DUAL",
        "SHEETS_PLUGIN_ID",
    ),
    (
        "stitch_backend.domains.plugin_runtime.mail_dual",
        "MAIL_DUAL",
        "MAIL_PLUGIN_ID",
    ),
    (
        "stitch_backend.domains.plugin_runtime.opencode_dual",
        "OPENCODE_DUAL",
        "OPENCODE_PLUGIN_ID",
    ),
    (
        "stitch_backend.domains.plugin_runtime.radar_dual",
        "RADAR_DUAL",
        "RADAR_PLUGIN_ID",
    ),
    (
        "stitch_backend.domains.plugin_runtime.cards_dual",
        "CARDS_DUAL",
        "CARDS" + "_PLUGIN_ID",
    ),
)


def _canonical_policy_command_name(name: str) -> str:
    """Return the canonical plugin identity for dispatcher dual aliases.

    Dispatcher dual routes take precedence over the command registry, so
    these aliases are canonicalized unconditionally.  Import failures are
    non-fatal: optional closed-zone dual modules may be absent from an
    open-core tree.
    """
    if name.startswith("plugin."):
        return name
    for module_name, mapping_attr, plugin_id_attr in _DUAL_ROUTE_TABLES:
        try:
            module = importlib.import_module(module_name)
            mapping = getattr(module, mapping_attr, {})
            plugin_command = mapping.get(name) if isinstance(mapping, dict) else None
            if isinstance(plugin_command, str) and plugin_command:
                plugin_id = getattr(module, plugin_id_attr, "")
                if isinstance(plugin_id, str) and plugin_id:
                    return f"plugin.{plugin_id}.{plugin_command}"
        except Exception:
            continue
    return name


def _plugin_command_policy(name: str) -> tuple[bool | None, tuple[str, ...]]:
    """Resolve manifest-declared plugin command policy.

    Returns ``(readonly, risk_categories)``.  ``readonly`` is tri-state:
    ``None`` means the host, command declaration, or a valid boolean readonly
    field could not be resolved and therefore remains fail-closed.  The
    canonical manifest field is ``riskCategories``; ``risk_categories`` and
    the older ``risk`` spelling are accepted for backward compatibility.
    Values may be a string or a list of strings.  Unknown category *values*
    are handled by the caller as fail-closed metadata rather than silently
    trusted.
    """
    if not name.startswith("plugin."):
        return None, ()
    rest = name[len("plugin.") :]
    dot = rest.find(".")
    if dot < 0:
        return None, ()
    plugin_id, command_name = rest[:dot], rest[dot + 1 :]
    try:
        from stitch_backend.domains.plugin_runtime import get_manifest

        manifest = get_manifest(plugin_id)
        contributions = getattr(manifest, "contributions", None) or {}
        commands = contributions.get("commands", []) if isinstance(contributions, dict) else []
        for entry in commands:
            if not isinstance(entry, dict) or entry.get("name") != command_name:
                continue
            risk: Any = ()
            risk_declared = False
            for risk_key in ("riskCategories", "risk_categories", "risk"):
                if risk_key in entry:
                    risk = entry[risk_key]
                    risk_declared = True
                    break
            risks: tuple[str, ...]
            if isinstance(risk, str):
                risks = (risk,)
            elif isinstance(risk, (list, tuple)):
                risks = tuple(str(item) for item in risk)
            elif not risk_declared:
                risks = ()
            else:
                # Malformed declarations are unknown policy metadata, not a
                # permissive absence of risk information.
                return None, ()
            readonly_raw = entry.get("readonly")
            readonly = readonly_raw if isinstance(readonly_raw, bool) else None
            return readonly, risks
    except Exception:
        pass
    return None, ()


def _registered_risk_categories(name: str) -> tuple[str, ...]:
    """Declarative risk metadata from the command registry, when imported."""
    try:
        from stitch_backend.core.command_registry import get_command_meta

        return tuple(get_command_meta(name).risk_categories)
    except Exception:
        return ()


def assess_command(name: str, params: dict[str, Any], mode: GuardMode) -> Assessment:
    policy_name = _canonical_policy_command_name(name)
    operational_strings: list[str] = []
    _collect_operational_strings(params, operational_strings)
    strings: list[str] = []
    truncated = [False]
    _flatten_strings(params, strings, truncated=truncated)
    merged = list(dict.fromkeys(operational_strings + strings))
    strings = merged[:_MAX_SCAN_STRINGS]
    if len(merged) > _MAX_SCAN_STRINGS:
        truncated[0] = True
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

    for category in _registered_risk_categories(policy_name):
        if category == "execution":
            raise_to(Severity.HIGH, "execution", "command executes caller-controlled code")
        elif category == "secret_access":
            raise_to(Severity.HIGH, "secret_access", "command reads or exports credential-bearing data")
        elif category == "control_plane_mutation":
            raise_to(Severity.HIGH, "control_plane_mutation", "command installs or mutates executable control-plane state")
        elif category == "security_weakening":
            raise_to(Severity.HIGH, "security_weakening", "command changes security enforcement")
        elif category == "network_egress":
            raise_to(Severity.MEDIUM, "network_egress", "command configures outbound network access")

    downloader_re = re.compile(r"(?i)\b(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|certutil|bitsadmin)\b")
    executor_re = re.compile(r"(?i)(?:\bsh\b|\bbash\b|\bpwsh\b|\bpowershell\b|\bpython\b|\biex\b|invoke-expression)")
    download_execute_hit = any(
        downloader_re.search(item) and executor_re.search(item)
        for item in strings
    )
    if _REMOTE_EXEC_RE.search(text) or download_execute_hit:
        raise_to(Severity.CRITICAL, "remote_code_execution", "download-and-execute shell pattern")
    elif _encoded_payload_hit(strings):
        raise_to(Severity.HIGH, "obfuscated_payload", "base64-encoded payload contains execution/control-plane/credential markers")
    if policy_name in _SECRET_ACCESS_COMMANDS:
        raise_to(Severity.HIGH, "secret_access", "command reads or exports credential-bearing data")
    if policy_name in _SECRET_BEARING_LISTING_COMMANDS and (
        params.get("includeSecrets") or params.get("include_secrets")
    ):
        raise_to(Severity.HIGH, "secret_access", "listing explicitly requests credential-bearing fields")
    if _SECURITY_DISABLE_RE.search(text) and policy_name == "security_guard_set_mode":
        raise_to(Severity.HIGH, "security_weakening", "attempt to change security/auth enforcement")
    if policy_name == "update_settings":
        settings_patch = params.get("settings", params)
        if settings_contain_security_control_key(settings_patch):
            raise_to(Severity.HIGH, "security_weakening", "settings patch changes security/auth enforcement")
        else:
            # Batch-upsert settings writes are ordinary application data unless
            # they structurally contain one of the protected control keys above.
            # Keep them LOW: the guard is for trust-boundary crossings, not a
            # journal/approval firewall for ordinary preference saves.
            raise_to(Severity.LOW, "settings_mutation", "ordinary application settings patch")
    if _CONTROL_PATH_RE.search(text):
        raise_to(Severity.HIGH, "control_plane_write", "agent/control-plane path appears in command parameters")
    if policy_name == "security_guard_set_operator_password":
        # Bootstrap cannot itself be deferred: on a fresh install there is no
        # operator proof yet, so deferral would deadlock first setup.  It is
        # nevertheless a high-severity security transition and must always be
        # journaled/UI-alerted instead of silently self-attested.
        raise_to(Severity.HIGH, "operator_bootstrap", "operator approval proof bootstrap or rotation")
    if policy_name in _CONTROL_PLANE_MUTATION_COMMANDS:
        raise_to(Severity.HIGH, "control_plane_mutation", "command installs or mutates executable control-plane state")
    elif policy_name.startswith("plugin."):
        plugin_readonly, plugin_risks = _plugin_command_policy(policy_name)
        plugin_deferrable = False
        for raw_category in plugin_risks:
            normalized = _normalize_declared_risk_category(raw_category)
            high_category = _PLUGIN_HIGH_RISK_CATEGORY_ALIASES.get(normalized)
            if high_category is not None:
                raise_to(
                    Severity.HIGH,
                    high_category,
                    f"plugin command declares a trust-boundary risk ({raw_category})",
                )
                plugin_deferrable = True
                continue
            medium_category = _PLUGIN_MEDIUM_RISK_CATEGORY_ALIASES.get(normalized)
            if medium_category is not None:
                raise_to(
                    Severity.MEDIUM,
                    medium_category,
                    f"plugin command declares a bounded operational risk ({raw_category})",
                )
                continue
            # Forward compatibility must not become silent downgrade: a
            # declared category this engine does not understand may encode a
            # newer dangerous capability, so it is fail-closed HIGH even though
            # undeclared ordinary plugin data writes are only MEDIUM.
            raise_to(
                Severity.HIGH,
                "control_plane_command",
                f"plugin command declares unrecognized risk category ({raw_category})",
            )
            plugin_deferrable = True
        if not plugin_deferrable and plugin_readonly is False:
            # Deliberate taxonomy boundary: ``readonly: false`` describes a
            # write inside the plugin's own state unless the manifest declares
            # a stronger capability.  It is not, by itself, evidence of host or
            # control-plane mutation.  Keep it visible in the journal but do
            # not spend one-shot operator approvals on ordinary plugin data.
            raise_to(
                Severity.MEDIUM,
                "plugin_data_mutation",
                "plugin command mutates plugin-local data",
            )
        elif not plugin_deferrable and plugin_readonly is None:
            # Missing host/command/readonly metadata is different from an
            # explicit ordinary write: absence of policy evidence remains
            # fail-closed HIGH and approval-gated in alarm mode.
            raise_to(Severity.HIGH, "control_plane_command", "plugin command policy is unavailable")
    elif policy_name in _CONTROL_PLANE_COMMANDS:
        raise_to(Severity.HIGH, "control_plane_command", "command changes execution/control-plane state")
    elif policy_name.startswith(_HOST_TOUCHING_PREFIXES):
        raise_to(Severity.HIGH, "host_execution", "command starts or controls host processes/browser state")
    elif policy_name in _NETWORK_HINT_COMMANDS or _URL_RE.search(text):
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

    if truncated[0]:
        write_like = False
        try:
            from stitch_backend.core.command_registry import get_command_meta

            meta = get_command_meta(policy_name)
            write_like = (not meta.readonly) or bool(meta.risk_categories)
        except Exception:
            write_like = severity in {Severity.HIGH, Severity.CRITICAL}
        # Plugin commands are not in the core registry, but an explicit
        # plugin-local write is still a write-like action for scan-cap policy:
        # the resource cap must never decide which half of a large mutable
        # payload was invisible to remote-execution/control-path detection.
        write_like = write_like or "plugin_data_mutation" in categories or "settings_mutation" in categories
        if severity in {Severity.HIGH, Severity.CRITICAL} or write_like:
            if write_like and severity in {Severity.LOW, Severity.MEDIUM}:
                severity = Severity.HIGH
            if "input_scan_truncated" not in categories:
                categories.append("input_scan_truncated")
            reasons.append("input scan hit resource cap on a high-risk action")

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
        rendered = json.dumps(redact_value(params), ensure_ascii=False, sort_keys=True)
        if len(rendered) > 2000:
            return rendered[:2000] + "...<truncated>"
        return rendered
    except Exception:
        return "{}"


def review_params(params: dict[str, Any]) -> str:
    """Untruncated operator-review rendering with credential values redacted.

    ``compact_params`` is a journal summary, not a review surface.  Approving
    a hash-bound action while seeing only a truncated prefix would make the
    operator blind to the payload they authorize, so pending approvals keep
    this complete redacted projection.  Secret-named values remain masked to
    avoid creating a new at-rest credential store.
    """
    try:
        return json.dumps(
            redact_value(params, string_limit=None),
            ensure_ascii=False,
            sort_keys=True,
        )
    except Exception:
        return "{}"
