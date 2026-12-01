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


async def request_caller_role(request: Request) -> str | None:
    """Best-effort effective caller role for legacy direct REST routes."""
    try:
        from stitch_backend.config import get_settings
        from stitch_backend.domains.auth.helpers import _current_user_optional

        user, preview_role, _raw = await _current_user_optional(request)
        if user is not None:
            return preview_role or user.role
        if get_settings().desktop_mode:
            return "admin"
    except Exception:
        return None
    return None


async def enforce_direct_guard(name: str, params: dict[str, Any], caller_role: str | None) -> None:
    assessment = await guard_command(name, params, caller_role)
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
