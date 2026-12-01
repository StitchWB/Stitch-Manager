"""Security guard operator commands."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from stitch_backend.config import _app_data_dir
from stitch_backend.core.command_registry import register_command
from stitch_backend.core.event_bus import event_bus

from .service import (
    approval_broadcast_view,
    approve_action,
    clear_events,
    get_config,
    get_continuation,
    list_approvals,
    list_events,
    reject_action,
    set_config,
)

_STEP_UP_LOCK = threading.Lock()
_STEP_UP_MAX_FAILURES = 5
_STEP_UP_LOCKOUT_SECONDS = 15 * 60


def _step_up_state_path():
    return _app_data_dir() / "security_guard_operator_lock.json"


def _read_step_up_state() -> dict[str, float]:
    try:
        raw = json.loads(_step_up_state_path().read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                "failures": float(raw.get("failures", 0) or 0),
                "lockedUntil": float(raw.get("lockedUntil", 0) or 0),
            }
    except Exception:
        pass
    return {"failures": 0.0, "lockedUntil": 0.0}


def _write_step_up_state(state: dict[str, float]) -> None:
    path = _step_up_state_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(path)


def _reset_step_up_throttle() -> None:
    with _STEP_UP_LOCK:
        try:
            _step_up_state_path().unlink(missing_ok=True)
        except Exception:
            pass


def _step_up_locked() -> bool:
    with _STEP_UP_LOCK:
        return time.time() < _read_step_up_state()["lockedUntil"]


def _record_step_up_failure() -> None:
    with _STEP_UP_LOCK:
        state = _read_step_up_state()
        failures = int(state["failures"]) + 1
        locked_until = state["lockedUntil"]
        if failures >= _STEP_UP_MAX_FAILURES:
            locked_until = time.time() + _STEP_UP_LOCKOUT_SECONDS
            failures = 0
        try:
            _write_step_up_state({"failures": float(failures), "lockedUntil": locked_until})
        except Exception:
            pass


async def _user_operators_exist() -> bool:
    try:
        from stitch_backend.database import run_in_read_session
        from stitch_backend.domains.auth.service import count_users

        return bool(await run_in_read_session(count_users))
    except Exception:
        return False


_OPERATOR_PASSWORD_KEY = "security.guard.operator_password_hash"


async def _operator_password_hash() -> str | None:
    """Return the dedicated desktop operator approval password hash, if configured."""
    try:
        from sqlalchemy import select

        from stitch_backend.database import run_in_read_session
        from stitch_backend.domains.settings.models import Setting

        async def _read(session):
            result = await session.execute(select(Setting).where(Setting.key == _OPERATOR_PASSWORD_KEY))
            row = result.scalar_one_or_none()
            return row.value if row is not None else None

        value = await run_in_read_session(_read)
        return value if isinstance(value, str) and value else None
    except Exception:
        return None


async def _store_operator_password(password: str) -> None:
    from stitch_backend.database import run_in_session
    from stitch_backend.domains.auth.service import hash_password
    from stitch_backend.domains.settings.service import SettingsService

    async def _write(session):
        await SettingsService(session).update({_OPERATOR_PASSWORD_KEY: hash_password(password)})

    await run_in_session(_write)


async def _operator_proof_required() -> bool:
    """Operator approvals always require a password proof.

    The boolean retains its original UI meaning: whether a password input must
    be shown.  ``operatorProofConfigured`` in the status response separately
    tells the UI whether any proof backend exists yet.
    """
    return True


async def _operator_proof_configured() -> bool:
    return await _user_operators_exist() or await _operator_password_hash() is not None


async def _verify_operator_step_up(params: dict[str, Any]) -> None:
    """Require password re-entry for operator-only security decisions.

    Admin API access is not enough: a local automation agent often inherits the
    desktop admin identity.  The proof is either the current authenticated
    operator account password or, on no-account desktop installs, the dedicated
    security operator password configured for this guard.
    """
    if _step_up_locked():
        raise ValueError("Operator approval is temporarily locked after repeated password failures")
    password = params.get("operatorPassword")
    if not isinstance(password, str) or not password:
        raise ValueError("Operator password re-entry is required for approval")

    from stitch_backend.database import run_in_read_session
    from stitch_backend.domains.auth.service import get_user, verify_password

    verified = False
    proof_available = False
    caller_id = params.get("_caller_user_id")
    if isinstance(caller_id, int):
        user = await run_in_read_session(lambda db: get_user(db, caller_id))
        if user is not None:
            proof_available = True
            if verify_password(password, user.password_hash):
                verified = True
    stored = await _operator_password_hash()
    if not verified and stored is not None:
        proof_available = True
        if verify_password(password, stored):
            verified = True

    if verified and stored is None:
        try:
            await _store_operator_password(password)
        except Exception:
            pass

    if not verified:
        _record_step_up_failure()
        if not proof_available:
            raise ValueError("Security operator password is not configured")
        raise ValueError("Invalid operator password")
    _reset_step_up_throttle()


async def _verify_security_control_step_up(params: dict[str, Any]) -> None:
    """Require direct proof for security mutations outside alarm deferral.

    In alarm mode these commands are deferred before execution; approving that
    deferred action is itself operator-proofed, so repeating the password inside
    the command would make exact-action retries impossible.  In off/monitor the
    mutation executes immediately, so proof must happen inline.
    """
    cfg = await get_config()
    from .policy import GuardMode

    if cfg["mode"] != GuardMode.ALARM:
        await _verify_operator_step_up(params)


@register_command("security_guard_status", readonly=True)
async def cmd_security_guard_status(params: dict) -> dict[str, Any]:
    cfg = await get_config()
    return {
        **cfg,
        "mode": cfg["mode"].value,
        "events": len(list_events(500)),
        "pending": len(list_approvals(500)),
        "requiresOperatorProof": await _operator_proof_required(),
        "operatorProofConfigured": await _operator_proof_configured(),
        "operatorPasswordConfigured": await _operator_password_hash() is not None,
    }


@register_command("security_guard_events", readonly=True, admin_only=True)
async def cmd_security_guard_events(params: dict) -> list[dict[str, Any]]:
    return list_events(int(params.get("limit", 100) or 100))


@register_command("security_guard_set_mode", admin_only=True, risk_categories=("control_plane_mutation", "security_weakening"), approval_class="once")
async def cmd_security_guard_set_mode(params: dict) -> dict[str, Any]:
    await _verify_security_control_step_up(params)
    cfg = await set_config(mode=str(params.get("mode", "monitor")))
    return {**cfg, "mode": cfg["mode"].value}


@register_command("security_guard_update_config", admin_only=True, risk_categories=("control_plane_mutation", "security_weakening"), approval_class="once")
async def cmd_security_guard_update_config(params: dict) -> dict[str, Any]:
    await _verify_security_control_step_up(params)
    cfg = await set_config(
        mode=params.get("mode"),
        notify_ui=params.get("notifyUi"),
        notify_log=params.get("notifyLog"),
        min_severity=params.get("minSeverity"),
    )
    return {**cfg, "mode": cfg["mode"].value}


@register_command("security_guard_clear_events", admin_only=True, risk_categories=("control_plane_mutation",), approval_class="once")
async def cmd_security_guard_clear_events(params: dict) -> dict[str, bool]:
    await _verify_security_control_step_up(params)
    clear_events()
    return {"success": True}


@register_command("security_guard_pending", readonly=True, admin_only=True)
async def cmd_security_guard_pending(params: dict) -> list[dict[str, Any]]:
    return list_approvals(int(params.get("limit", 100) or 100))


@register_command("security_guard_approve", admin_only=True)
async def cmd_security_guard_approve(params: dict) -> dict[str, Any]:
    await _verify_operator_step_up(params)
    record = approve_action(str(params.get("approvalId", "")))
    if record is None:
        raise ValueError("Unknown or already resolved approval id")
    await event_bus.emit("security.guard.approval_resolved", approval_broadcast_view(record))
    return {"success": True, "approval": record, "retryCommand": True}


@register_command("security_guard_reject", admin_only=True)
async def cmd_security_guard_reject(params: dict) -> dict[str, Any]:
    await _verify_operator_step_up(params)
    record = reject_action(str(params.get("approvalId", "")))
    if record is None:
        raise ValueError("Unknown or already resolved approval id")
    await event_bus.emit("security.guard.approval_resolved", approval_broadcast_view(record))
    return {"success": True, "approval": record}


@register_command("security_guard_set_operator_password", admin_only=True)
async def cmd_security_guard_set_operator_password(params: dict) -> dict[str, Any]:
    """Bootstrap or rotate the dedicated desktop operator approval password.

    Once any operator proof exists, rotation requires current-password proof.
    The initial no-account bootstrap is necessarily local-machine trust, but it
    creates the boundary that later prompt-injected automation cannot silently
    reproduce.
    """
    password = params.get("newOperatorPassword") or params.get("operatorPassword")
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Operator password must contain at least 8 characters")
    proof_exists = await _operator_proof_configured()
    if proof_exists:
        current = params.get("currentOperatorPassword")
        if not isinstance(current, str) or not current:
            raise ValueError("Current operator password is required")
        await _verify_operator_step_up({**params, "operatorPassword": current})
    await _store_operator_password(password)
    return {"success": True, "operatorPasswordConfigured": True}


@register_command("security_guard_continuation", readonly=True)
async def cmd_security_guard_continuation(params: dict) -> dict[str, Any]:
    record = get_continuation(str(params.get("continuationId") or params.get("approvalId") or ""))
    if record is None:
        raise ValueError("Unknown continuation id")
    return record
