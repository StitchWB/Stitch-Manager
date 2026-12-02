"""Shared command invocation logic for MCP server and CLI.

Centralizes:
- WRITE_COMMANDS set (commands that mutate state)
- serialise() function (convert handler results to JSON-safe data)
- invoke_command() with safety guards (kill-switch, dry-run, journal)
- invoke_command_safe() wrapper that returns structured results
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

from pydantic import ValidationError

from stitch_backend.core.command_registry import (
    CommandNotFoundError as RegistryCommandNotFoundError,
)
from stitch_backend.core.command_registry import (
    get_command_handler,
    get_command_meta,
    list_commands,
)
from stitch_backend.core.errors import (
    CommandNotFoundError,
    ErrorCode,
    PermissionDeniedError,
    SecurityGuardError,
    StitchError,
    WriteBlockedError,
)
from stitch_backend.domains.mcp_bridge.service import (
    append_critical_journal,
    dry_run_enabled,
    ensure_write_allowed,
)

logger = logging.getLogger(__name__)

# Write commands not visible to this registry in open-core builds — they are
# registered by the plugin host in full builds.  Kept as a membership
# fallback so the write guard still applies if one of them is invoked by
# name through a path that predates registration (their handler lookup
# fails before the guard runs, so unregistered names are otherwise inert).
_EXTERNAL_WRITE_COMMANDS: frozenset[str] = frozenset(
    {
        "auto_register",
        "cancel_registration",
        "start_python_autoreg_job",
        "start_registration",
        "start_turnstile_solver",
        "stop_turnstile_solver",
    }
)

# Operator-only security controls are intentionally unavailable to the default
# agent role even if registration metadata is missing or drifts.  This mirrors
# the MCP tool policy without importing MCP code into core.  An explicitly
# admin-attributed local CLI invocation may still use them because that is the
# operator surface; unattended/agent-like invocations resolve to ``agent`` and
# fail closed here.  This is a role/surface control, not proof of humanity.
_OPERATOR_ONLY_COMMANDS: frozenset[str] = frozenset(
    {
        "security_guard_approve",
        "security_guard_reject",
        "security_guard_set_mode",
        "security_guard_update_config",
        "security_guard_clear_events",
        "security_guard_events",
        "security_guard_pending",
        "security_guard_set_operator_password",
    }
)


class _WriteCommandView:
    """Live ``name in WRITE_COMMANDS`` membership test over the registry.

    Historically ``WRITE_COMMANDS`` was a hand-maintained set; it drifted —
    mutating commands (notably most of ai_gateway) were never added, so they
    bypassed the autonomy/kill-switch guard and the critical-action journal.

    Membership is now DERIVED: ``CommandMeta.readonly`` defaults to False,
    so any registered command that does not explicitly opt into
    ``readonly=True`` counts as a write.  A new mutating command can no
    longer silently escape the guard.  Unregistered names fall back to the
    plugin-owned list above.
    """

    @staticmethod
    def snapshot() -> set[str]:
        """Materialize the current write-command set (for tests/introspection)."""
        return {
            name for name in list_commands() if not get_command_meta(name).readonly
        } | _EXTERNAL_WRITE_COMMANDS

    def __contains__(self, name: object) -> bool:
        if not isinstance(name, str):
            return False
        try:
            return not get_command_meta(name).readonly
        except RegistryCommandNotFoundError:
            return name in _EXTERNAL_WRITE_COMMANDS

    def __iter__(self) -> Iterator[str]:
        return iter(sorted(self.snapshot()))

    def __len__(self) -> int:
        return len(self.snapshot())


# Commands that mutate state — must pass safety checks.
WRITE_COMMANDS = _WriteCommandView()


def serialise(value: Any) -> Any:
    """Coerce handler return value into JSON-safe data.

    Handles:
    - None → {}
    - Pydantic models → dict (with by_alias=True for camelCase)
    - Lists of Pydantic models → list of dicts
    - Primitives → pass through
    """
    if value is None:
        return {}
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True)
    if isinstance(value, list) and value and hasattr(value[0], "model_dump"):
        return [v.model_dump(mode="json", by_alias=True) for v in value]
    return value


def strip_caller_metadata(value: Any) -> Any:
    """Remove caller-identity keys recursively from untrusted command input."""
    if isinstance(value, dict):
        return {
            key: strip_caller_metadata(item)
            for key, item in value.items()
            if not str(key).startswith("_caller_")
        }
    if isinstance(value, list):
        return [strip_caller_metadata(item) for item in value]
    return value


def _apply_trusted_caller(args: dict, trusted_caller: dict[str, Any] | None) -> dict:
    stripped = strip_caller_metadata(args)
    clean: dict[str, Any] = stripped if isinstance(stripped, dict) else {}
    if trusted_caller:
        for key, value in trusted_caller.items():
            if str(key).startswith("_caller_") and value is not None:
                if key == "_caller_role" and isinstance(value, str):
                    value = value.strip().lower()
                clean[key] = value
    if clean.get("_caller_role") is None:
        clean["_caller_role"] = (os.getenv("STITCH_COMMAND_CALLER_ROLE") or "agent").strip().lower() or "agent"
    # Transport provenance: this invoke layer is only reachable through the
    # local CLI / MCP surfaces — never through the network API (the HTTP
    # dispatcher calls handlers directly and strips every client-supplied
    # ``_caller_*`` key, so this marker is unforgeable from the network).
    # Security-sensitive bootstrap paths use it to distinguish a same-user
    # local operator shell from network automation.
    if clean.get("_caller_transport") is None:
        clean["_caller_transport"] = "local"
    return clean


async def invoke_command(name: str, args: dict, *, trusted_caller: dict[str, Any] | None = None) -> Any:
    """Invoke a command handler by name, with safety guards for writes.

    Raises:
        CommandNotFoundError: If command is not registered
        WriteBlockedError: If write command is blocked by safety guards
        ValidationError: If Pydantic validation fails
        Exception: Any other error from handler execution
    """
    # Check command exists (raises RegistryCommandNotFoundError if not)
    try:
        handler = get_command_handler(name)
    except RegistryCommandNotFoundError:
        raise CommandNotFoundError(name) from None

    args = _apply_trusted_caller(args, trusted_caller)

    # The HTTP dispatcher has always enforced CommandMeta.admin_only before
    # security-guard queueing.  The shared CLI/MCP invoke path must do the same:
    # otherwise a caller denied by HTTP could create approvals or execute host
    # control-plane mutations simply by choosing another local transport.  In
    # particular, the default CLI/MCP caller is least-privilege ``agent``.
    # Explicit local-operator CLI use can opt into ``admin`` attribution via
    # STITCH_COMMAND_CALLER_ROLE=admin, but that environment variable is an
    # attribution mechanism for an already trusted same-user operator — it is
    # not authentication and is documented as such rather than treated as a
    # human-proof boundary.
    meta = get_command_meta(name)
    caller_role = args.get("_caller_role")
    if (meta.admin_only or name in _OPERATOR_ONLY_COMMANDS) and caller_role != "admin":
        raise PermissionDeniedError(name, caller_role if isinstance(caller_role, str) else None)

    # Centralized section authorization, same metadata and semantics as the
    # HTTP dispatcher, enforced before security-guard queueing so a caller
    # who lacks the permission cannot create approval noise through the
    # CLI/MCP transport either.  The documented local-operator transport
    # model is preserved: auth-disabled desktop short-circuits to allowed
    # inside permission_allows, and an operator-attributed local admin
    # (STITCH_COMMAND_CALLER_ROLE=admin) passes the admin hard rule exactly
    # like the HTTP path.  The default least-privilege ``agent`` role is
    # checked against the same matrix a web caller would be.
    from stitch_backend.core.authorization import enforce_required_permission

    denied_key = await enforce_required_permission(
        name,
        meta.required_permission,
        caller_role if isinstance(caller_role, str) else None,
    )
    if denied_key is not None:
        raise PermissionDeniedError(
            name,
            caller_role if isinstance(caller_role, str) else None,
            permission=denied_key,
        )

    from stitch_backend.domains.security_guard.policy import Decision
    from stitch_backend.domains.security_guard.service import guard_command

    guard_assessment = await guard_command(name, args, args.get("_caller_role"))
    if guard_assessment.decision in {Decision.BLOCK, Decision.DEFER}:
        raise SecurityGuardError(
            name,
            guard_assessment.decision.value,
            guard_assessment.reason,
            guard_assessment.approval_id,
        )

    # Safety guards for write commands
    if name in WRITE_COMMANDS:
        try:
            ensure_write_allowed(name)
        except Exception as e:
            raise WriteBlockedError(name, str(e)) from None

    # Dry-run mode: return preview without executing
    if dry_run_enabled():
        result = {"dryRun": True, "command": name, "args": args}
        append_critical_journal(name, args, result)
        return result

    # Execute handler
    result = await handler(args)
    result = serialise(result)

    # Journal write commands
    if name in WRITE_COMMANDS:
        append_critical_journal(name, args, result)

    return result


async def invoke_command_safe(name: str, args: dict, *, trusted_caller: dict[str, Any] | None = None) -> dict[str, Any]:
    """Invoke a command and return structured result (ok/error).

    Returns:
        {"ok": True, "data": ...} on success
        {"ok": False, "error": {"code": ..., "message": ..., "details": ...}} on failure
    """
    try:
        result = await invoke_command(name, args, trusted_caller=trusted_caller)
        return {"ok": True, "data": result}

    except StitchError as e:
        # Already structured (CommandNotFoundError, WriteBlockedError)
        return {"ok": False, "error": e.to_dict()}

    except ValidationError as e:
        # Pydantic validation errors → structured details
        return {
            "ok": False,
            "error": {
                "code": ErrorCode.VALIDATION.value,
                "message": "Invalid arguments",
                "details": e.errors(),
            },
        }

    except Exception as e:
        # Unexpected errors
        logger.exception(f"Unexpected error in command '{name}'")
        return {
            "ok": False,
            "error": {
                "code": ErrorCode.INTERNAL.value,
                "message": str(e),
                "details": {},
            },
        }
