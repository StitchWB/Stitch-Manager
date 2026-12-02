"""Security guard operator commands."""

from __future__ import annotations

import json
import threading
import time
from typing import Any, cast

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
_STEP_UP_MAX_LOCKOUT_MULTIPLIER = 16
_STEP_UP_GLOBAL_KEY = "global"


def _step_up_state_path():
    return _app_data_dir() / "security_guard_operator_lock.json"


def _empty_step_up_counter() -> dict[str, float]:
    return {
        "failures": 0.0,
        "cumulativeFailures": 0.0,
        "lockedUntil": 0.0,
        "lockCycles": 0.0,
    }


def _normalize_step_up_counter(raw: Any) -> dict[str, float]:
    counter = _empty_step_up_counter()
    if isinstance(raw, dict):
        for key in counter:
            try:
                counter[key] = float(raw.get(key, 0) or 0)
            except (TypeError, ValueError):
                counter[key] = 0.0
    return counter


def _read_step_up_state() -> dict[str, Any]:
    """Read interprocess throttle state, migrating the legacy global-only schema."""
    try:
        raw = json.loads(_step_up_state_path().read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}

    if "global" in raw or "callers" in raw:
        callers_value = raw.get("callers")
        callers_raw = cast("dict[Any, Any]", callers_value) if isinstance(callers_value, dict) else {}
        return {
            "global": _normalize_step_up_counter(raw.get("global")),
            "callers": {
                str(key): _normalize_step_up_counter(value)
                for key, value in callers_raw.items()
            },
        }

    # Legacy schema: one global counter, reset whenever a lock started.  Keep
    # its evidence as cumulative history rather than treating migration as a
    # clean slate.
    legacy = _normalize_step_up_counter(raw)
    legacy["cumulativeFailures"] = max(legacy["cumulativeFailures"], legacy["failures"])
    if legacy["lockedUntil"] > 0 and legacy["lockCycles"] == 0:
        legacy["lockCycles"] = 1.0
    return {"global": legacy, "callers": {}}


def _write_step_up_state(state: dict[str, Any]) -> None:
    path = _step_up_state_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(path)


def _reset_step_up_throttle() -> None:
    """Test/emergency helper: remove all local throttle evidence."""
    with _STEP_UP_LOCK:
        try:
            _step_up_state_path().unlink(missing_ok=True)
        except Exception:
            pass


def _step_up_identity(params: dict[str, Any] | None = None) -> str:
    """Return the best server-resolved caller key for step-up throttling.

    ``_caller_*`` keys are stripped from client input and re-injected by the
    dispatcher/invoke layer, so they are meaningful here.  A user id is the
    strongest key; username and role are progressive fallbacks for legacy
    desktop flows.  Completely unattributed internal calls share the global
    fallback bucket rather than becoming unthrottled.
    """
    params = params or {}
    user_id = params.get("_caller_user_id")
    if isinstance(user_id, int) and user_id > 0:
        return f"user:{user_id}"
    username = params.get("_caller_username")
    if isinstance(username, str) and username.strip():
        return "user-name:" + username.strip().lower()
    role = params.get("_caller_role")
    if isinstance(role, str) and role.strip():
        return "role:" + role.strip().lower()
    return _STEP_UP_GLOBAL_KEY


def _step_up_counter(state: dict[str, Any], identity: str, *, create: bool = False) -> dict[str, float]:
    if identity == _STEP_UP_GLOBAL_KEY:
        return cast("dict[str, float]", state["global"])
    callers = cast("dict[str, dict[str, float]]", state.setdefault("callers", {}))
    if create:
        return callers.setdefault(identity, _empty_step_up_counter())
    return callers.get(identity, _empty_step_up_counter())


def _step_up_locked(identity: str | None = None) -> bool:
    with _STEP_UP_LOCK:
        state = _read_step_up_state()
        counter = _step_up_counter(state, identity or _STEP_UP_GLOBAL_KEY)
        return time.time() < counter["lockedUntil"]


def _record_step_up_failure(identity: str | None = None) -> None:
    with _STEP_UP_LOCK:
        identity = identity or _STEP_UP_GLOBAL_KEY
        state = _read_step_up_state()
        counter = _step_up_counter(state, identity, create=True)
        counter["failures"] = float(int(counter["failures"]) + 1)
        counter["cumulativeFailures"] = float(int(counter["cumulativeFailures"]) + 1)
        if counter["failures"] >= _STEP_UP_MAX_FAILURES:
            # Evidence is cumulative and lock cycles are never erased by time.
            # A caller cannot obtain a permanently fresh 15-minute cycle merely
            # by waiting for expiry; each repeated cycle doubles the cool-down
            # up to a bounded operational maximum.
            counter["lockCycles"] = float(int(counter["lockCycles"]) + 1)
            multiplier = min(
                _STEP_UP_MAX_LOCKOUT_MULTIPLIER,
                2 ** max(0, int(counter["lockCycles"]) - 1),
            )
            counter["lockedUntil"] = time.time() + _STEP_UP_LOCKOUT_SECONDS * multiplier
            counter["failures"] = 0.0
        try:
            _write_step_up_state(state)
        except Exception:
            pass


def _clear_step_up_throttle(identity: str | None = None) -> None:
    """Clear the successful caller's bucket without erasing other callers' evidence."""
    with _STEP_UP_LOCK:
        if not _step_up_state_path().exists():
            return
        identity = identity or _STEP_UP_GLOBAL_KEY
        state = _read_step_up_state()
        if identity == _STEP_UP_GLOBAL_KEY:
            state["global"] = _empty_step_up_counter()
        else:
            state.setdefault("callers", {}).pop(identity, None)
        try:
            _write_step_up_state(state)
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


async def _operator_proof_source() -> str:
    """Return how operator proof is currently backed: dedicated/account/none."""
    if await _operator_password_hash() is not None:
        return "dedicated"
    if await _user_operators_exist():
        return "account"
    return "none"


async def _verify_operator_step_up(params: dict[str, Any]) -> None:
    """Require password re-entry for operator-only security decisions.

    Admin API access is not enough: a local automation agent often inherits the
    desktop admin identity.  The proof is either the current authenticated
    operator account password or, on no-account desktop installs, the dedicated
    security operator password configured for this guard.
    """
    identity = _step_up_identity(params)
    if _step_up_locked(identity):
        raise ValueError("Operator approval is temporarily locked after repeated password failures")
    password = params.get("operatorPassword")
    if not isinstance(password, str) or not password:
        raise ValueError("Operator password re-entry is required for approval")

    from stitch_backend.database import run_in_read_session
    from stitch_backend.domains.auth.service import get_user, verify_password

    verified = False
    proof_available = False
    stored = await _operator_password_hash()
    if stored is not None:
        # A dedicated operator secret is a capability split: once configured,
        # it is the only acceptable approval proof.  Otherwise an attacker who
        # managed to create or compromise any admin account before bootstrap
        # would retain permanent self-approval power through that account
        # password even after the operator tried to separate the boundary.
        proof_available = True
        if verify_password(password, stored):
            verified = True
    else:
        caller_id = params.get("_caller_user_id")
        if isinstance(caller_id, int):
            user = await run_in_read_session(lambda db: get_user(db, caller_id))
            if user is not None:
                proof_available = True
                if verify_password(password, user.password_hash):
                    verified = True

    # Never copy an account password into the dedicated operator store as a
    # side effect of a successful approval.  Live account-password verification
    # remains valid while that account/password exists, but a separate operator
    # secret is created only through the explicit bootstrap/rotation command.
    if not verified:
        _record_step_up_failure(identity)
        if not proof_available:
            raise ValueError("Security operator password is not configured")
        raise ValueError("Invalid operator password")
    _clear_step_up_throttle(identity)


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


@register_command("security_posture", readonly=True, admin_only=True)
async def cmd_security_posture(params: dict) -> dict[str, Any]:
    """Return the effective deployment posture without exposing secrets."""
    from stitch_backend.config import get_settings
    from stitch_backend.core.security_posture import build_security_posture

    return await build_security_posture(get_settings())


@register_command("security_guard_status", readonly=True, admin_only=True)
async def cmd_security_guard_status(params: dict) -> dict[str, Any]:
    cfg = await get_config()
    return {
        **cfg,
        "mode": cfg["mode"].value,
        "events": len(list_events(500)),
        "pending": len(list_approvals(500)),
        "requiresOperatorProof": await _operator_proof_required(),
        "operatorProofConfigured": await _operator_proof_configured(),
        "operatorProofSource": await _operator_proof_source(),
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
        notify_ui_severity=params.get("notifyUiSeverity"),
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


def _audit_approval_resolution(event_type: str, params: dict, record: dict[str, Any], outcome: str) -> None:
    """Best-effort central audit entry for an operator approval decision."""
    try:
        from stitch_backend.domains.security_audit.journal import record_audit_event

        caller_user_id = params.get("_caller_user_id")
        record_audit_event(
            event_type,
            actor_role=params.get("_caller_role") if isinstance(params.get("_caller_role"), str) else None,
            actor_user_id=caller_user_id if isinstance(caller_user_id, int) else None,
            actor_username=params.get("_caller_username") if isinstance(params.get("_caller_username"), str) else None,
            command=str(record.get("command") or "") or None,
            decision=outcome,
            outcome=outcome,
            target=str(record.get("id") or "") or None,
            provenance={"source": "security_guard"},
            detail={
                "severity": record.get("severity"),
                "requestedBy": record.get("callerUsername") or record.get("callerRole"),
            },
        )
    except Exception:
        pass


@register_command("security_guard_approve", admin_only=True)
async def cmd_security_guard_approve(params: dict) -> dict[str, Any]:
    await _verify_operator_step_up(params)
    record = approve_action(str(params.get("approvalId", "")))
    if record is None:
        raise ValueError("Unknown or already resolved approval id")
    _audit_approval_resolution("approval.approved", params, record, "approved")
    await event_bus.emit("security.guard.approval_resolved", approval_broadcast_view(record))
    return {"success": True, "approval": record, "retryCommand": True}


@register_command("security_guard_reject", admin_only=True)
async def cmd_security_guard_reject(params: dict) -> dict[str, Any]:
    await _verify_operator_step_up(params)
    record = reject_action(str(params.get("approvalId", "")))
    if record is None:
        raise ValueError("Unknown or already resolved approval id")
    _audit_approval_resolution("approval.rejected", params, record, "rejected")
    await event_bus.emit("security.guard.approval_resolved", approval_broadcast_view(record))
    return {"success": True, "approval": record}


@register_command("security_guard_set_operator_password", admin_only=True)
async def cmd_security_guard_set_operator_password(params: dict) -> dict[str, Any]:
    """Bootstrap or rotate the dedicated desktop operator approval password.

    This command is deliberately operator-initiated, not a silent side effect
    of account setup or of the first successful approval.  Rotation requires
    current-password proof.  Initial bootstrap requires an explicit
    ``operatorInitiated`` acknowledgement plus the admin surface; the default
    agent role cannot reach it through HTTP, MCP, or the CLI invoke layer.
    Zero-state bootstrap additionally requires operator presence beyond the
    network API: an authenticated user identity, the local CLI/MCP
    transport, or out-of-band seeding (setup-time operatorPassword /
    STITCH_OPERATOR_PASSWORD) — see the branch below.

    Residual boundary, stated honestly: on a passwordless single-user desktop
    the web server treats local unauthenticated UI callers as admin, and any
    equally privileged same-user malware/automation can drive that UI or edit
    local state directly.  ``operatorInitiated`` is therefore a friction and
    accident/self-approval control, not cryptographic proof that a human hand
    pressed the button.  No perfect same-user human-proof boundary exists
    without an external authenticator or OS-mediated user verification.
    """
    if params.get("_caller_role") != "admin":
        raise ValueError("Operator password configuration requires an admin operator")
    password = params.get("newOperatorPassword") or params.get("operatorPassword")
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Operator password must contain at least 8 characters")
    proof_exists = await _operator_proof_configured()
    if proof_exists:
        current = params.get("currentOperatorPassword")
        if not isinstance(current, str) or not current:
            raise ValueError("Current operator password is required")
        await _verify_operator_step_up({**params, "operatorPassword": current})
    elif params.get("operatorInitiated") is not True:
        raise ValueError("Explicit operator-initiated bootstrap confirmation is required")
    else:
        # Zero-state bootstrap (no users, no dedicated proof): self-attested
        # ``operatorInitiated`` is not enough on the network API — an
        # unauthenticated desktop-admin-attributed caller is indistinguishable
        # from same-user automation, so API-only self-bootstrap is closed.
        # Accepted proofs of operator presence:
        #   1. an authenticated user identity (``_caller_user_id`` injected
        #      server-side from a real session — only reachable when the
        #      proof-existence probe failed despite existing users), or
        #   2. the local CLI/MCP transport (``_caller_transport == "local"``
        #      injected by the invoke layer, unforgeable from the network), or
        #   3. out-of-band seeding: STITCH_OPERATOR_PASSWORD at startup, or
        #      the operatorPassword field of first-admin /api/auth/setup.
        # First setup is not deadlocked: once any user exists the rotation
        # branch above applies with the account password as proof.
        caller_user_id = params.get("_caller_user_id")
        authenticated = isinstance(caller_user_id, int) and caller_user_id > 0
        local_transport = params.get("_caller_transport") == "local"
        if not (authenticated or local_transport):
            raise ValueError(
                "Zero-state operator password bootstrap is not available on the "
                "network API: seed it during first-admin setup (operatorPassword), "
                "set STITCH_OPERATOR_PASSWORD before first run, or use the local "
                "CLI (STITCH_COMMAND_CALLER_ROLE=admin stitch run "
                "security_guard_set_operator_password)"
            )
    await _store_operator_password(password)
    return {"success": True, "operatorPasswordConfigured": True}


@register_command("security_guard_continuation", readonly=True)
async def cmd_security_guard_continuation(params: dict) -> dict[str, Any]:
    record = get_continuation(str(params.get("continuationId") or params.get("approvalId") or ""))
    if record is None:
        raise ValueError("Unknown continuation id")
    return record
