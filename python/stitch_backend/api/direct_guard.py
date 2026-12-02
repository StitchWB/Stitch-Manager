"""Security-guard enforcement for direct REST mutation routes.

Most backend mutations flow through the command dispatcher.  A small number of
older REST routers mutate security/control-plane state directly; this helper
gives those routes the same block/defer contract without rewriting them as
commands first.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

from stitch_backend.domains.security_guard.policy import Decision
from stitch_backend.domains.security_guard.service import guard_command


async def request_caller_identity(request: Request) -> dict[str, Any]:
    """Best-effort server-resolved caller identity for legacy direct REST routes."""
    try:
        from stitch_backend.config import get_settings
        from stitch_backend.domains.auth.helpers import _current_user_optional

        user, preview_role, _raw = await _current_user_optional(request)
        if user is not None:
            return {
                "role": preview_role or user.role,
                "user_id": user.id,
                "username": user.username,
                "telegram_id": user.telegram_id,
            }
        settings = get_settings()
        from stitch_backend.core.net_boundary import is_local_operator_connection

        machine_owner_mode = not getattr(settings, "auth_enabled", True) or getattr(settings, "desktop_mode", False)
        if machine_owner_mode and is_local_operator_connection(request, settings):
            return {"role": "admin", "user_id": None, "username": None, "telegram_id": None}
    except Exception:
        pass
    return {"role": None, "user_id": None, "username": None, "telegram_id": None}


async def request_caller_role(request: Request) -> str | None:
    """Best-effort effective caller role for legacy direct REST routes."""
    return (await request_caller_identity(request)).get("role")


async def enforce_direct_guard(
    name: str,
    params: dict[str, Any],
    caller_role: str | None = None,
    *,
    request: Request | None = None,
    caller_user_id: int | None = None,
    caller_username: str | None = None,
) -> None:
    """Enforce guard policy with server-attributed caller identity in params.

    The exact-action approval fingerprint intentionally includes trusted
    ``_caller_*`` metadata.  Direct REST routes therefore must not pass a
    literal role while omitting the user id: two different admins would share
    one approval otherwise.  ``request`` is the preferred input because it
    re-resolves the session server-side; the keyword arguments remain as an
    explicit compatibility path for routes/tests that already resolved a user.
    """
    from stitch_backend.core.invoke import strip_caller_metadata

    clean = strip_caller_metadata(params)
    if not isinstance(clean, dict):
        clean = {}

    if request is not None:
        identity = await request_caller_identity(request)
        caller_role = identity.get("role")
        caller_user_id = identity.get("user_id")
        caller_username = identity.get("username")
        caller_telegram_id = identity.get("telegram_id")
    else:
        caller_telegram_id = None

    if caller_role is not None:
        clean["_caller_role"] = caller_role
    if caller_user_id is not None:
        clean["_caller_user_id"] = caller_user_id
    if caller_username is not None:
        clean["_caller_username"] = caller_username
    if caller_telegram_id is not None:
        clean["_caller_telegram_id"] = caller_telegram_id

    assessment = await guard_command(name, clean, caller_role)
    if assessment.decision == Decision.BLOCK:
        raise HTTPException(
            status_code=403,
            detail=f"Security guard blocked '{name}': {assessment.reason}",
        )
    if assessment.decision == Decision.DEFER:
        raise HTTPException(
            status_code=423,
            detail={
                "error": "security_guard_deferred",
                "message": f"Security guard deferred '{name}': {assessment.reason}",
                "approvalId": assessment.approval_id,
                "retryAfterApproval": True,
            },
        )
