"""Public auth entry points: status, password login, Telegram code login."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from stitch_backend.config import get_settings
from stitch_backend.core.exceptions import StitchError
from stitch_backend.database import run_in_session
from stitch_backend.domains.auth import service as auth_service
from stitch_backend.domains.auth.helpers import (
    LoginResponse,
    UserPublic,
    _set_session_cookie,
    _user_public,
    session_request_metadata,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()
logger = logging.getLogger(__name__)


def _audit_login(
    *,
    method: str,
    outcome: str,
    username: str | None,
    user_id: int | None = None,
    role: str | None = None,
    client_host: str | None = None,
    detail: dict | None = None,
) -> None:
    """Best-effort central audit entry for an authentication outcome."""
    try:
        from stitch_backend.domains.security_audit.journal import record_audit_event

        record_audit_event(
            "auth.login",
            actor_role=role,
            actor_user_id=user_id,
            actor_username=username if outcome == "success" else None,
            route=f"/api/auth/login ({method})",
            decision="allow" if outcome == "success" else "deny",
            outcome=outcome,
            target=username,
            provenance={"source": "auth", "method": method, "clientIp": client_host},
            detail=detail or {},
        )
    except Exception:
        pass


class StatusResponse(BaseModel):
    enabled: bool
    has_users: bool
    required: bool
    enforce_login: bool
    tg_auth_mode: str


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


@router.get("/status", response_model=StatusResponse)
async def get_status() -> StatusResponse:
    """Always-public: report whether auth is on, whether any users exist,
    and whether login is currently required.

    Effective ``required = auth_required OR (has_users AND enforce_login)``.
    A fresh desktop with no users and no ``STITCH_AUTH_REQUIRED`` env var
    reports ``required=False`` — the app is usable without login.  Once a
    user is created via ``/api/auth/setup``, ``has_users`` flips to ``True``
    and login becomes mandatory *unless* an admin has set
    ``enforce_login=False`` via ``POST /api/auth/policy``.  VDS deployments
    set ``STITCH_AUTH_REQUIRED=1`` to enforce login from the first run
    (bypasses the ``enforce_login`` toggle entirely).
    """
    settings = get_settings()
    if not settings.auth_enabled:
        return StatusResponse(
            enabled=False,
            has_users=False,
            required=False,
            enforce_login=True,
            tg_auth_mode=settings.tg_auth_mode,
        )
    from stitch_backend.database import get_db

    # Shielded lifecycle (read-only; the exit commit is a no-op).
    async with get_db() as db:
        count = await auth_service.count_users(db)
        enforce_login = await auth_service.get_enforce_login(db)
    has_users = count > 0
    required = settings.auth_required or (has_users and enforce_login)
    return StatusResponse(
        enabled=True,
        has_users=has_users,
        required=required,
        enforce_login=enforce_login,
        tg_auth_mode=settings.tg_auth_mode,
    )


@router.post("/login", response_model=LoginResponse)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
) -> LoginResponse:
    """Authenticate and set a session cookie.  401 on bad credentials."""
    settings = get_settings()
    if not settings.auth_enabled:
        # When auth is off, login is a no-op — return a synthetic user so the frontend can call this unconditionally.
        return LoginResponse(
            user=UserPublic(id=0, username="", role="user", created_at="")
        )

    # Password login is an online guessing endpoint.  Reuse the persistent
    # interprocess step-up throttle evidence rather than adding a parallel
    # in-memory-only counter that disappears on restart or differs between
    # backend/MCP processes.  The key is composite account+source-IP: failures
    # still throttle one guessing source, but an attacker cannot create a
    # global account lockout for the victim merely by knowing their username.
    from stitch_backend.core.net_boundary import client_ip_for_throttle
    from stitch_backend.domains.security_guard.commands import (
        _clear_step_up_throttle,
        _record_step_up_failure,
        _step_up_locked,
    )

    client_host = client_ip_for_throttle(request)
    throttle_identity = "login:" + body.username.strip().lower() + "@" + client_host
    if _step_up_locked(throttle_identity):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Login is temporarily locked after repeated password failures",
        )

    session_metadata = session_request_metadata(request)

    async def _op(session: AsyncSession):
        user = await auth_service.authenticate(session, body.username, body.password)
        raw_token, expires_at = await auth_service.create_session(
            session, user.id, **session_metadata
        )
        return user, raw_token, expires_at

    try:
        user, raw_token, expires_at = await run_in_session(_op)
    except StitchError as exc:
        _record_step_up_failure(throttle_identity)
        _audit_login(
            method="password",
            outcome="failure",
            username=body.username,
            client_host=client_host,
            detail={"error": str(exc.detail)[:200]},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=exc.detail,
        ) from exc
    _clear_step_up_throttle(throttle_identity)
    _audit_login(
        method="password",
        outcome="success",
        username=user.username,
        user_id=user.id,
        role=user.role,
        client_host=client_host,
    )

    # Set cookie — single source of truth for cookie attributes.
    _set_session_cookie(response, request, raw_token, expires_at)
    return LoginResponse(user=_user_public(user))


class TelegramLoginRequest(BaseModel):
    """Body for POST /api/auth/login_telegram."""

    code: str


@router.post("/login_telegram")
async def login_telegram(
    body: TelegramLoginRequest,
    request: Request,
    response: Response,
) -> dict:
    """Exchange a one-time Telegram-bot code for a session cookie.

    Public (listed in ``PUBLIC_PATHS``) — the one-time code IS the
    credential.  The core lives in :mod:`telegram_commands` and is shared
    with the ``login_telegram`` command (desktop dispatcher path).
    """
    from stitch_backend.domains.auth.telegram_commands import (
        _map_activation_error,
        _sync_role_and_tier,
        exchange_telegram_code,
    )

    # Symmetric with /telegram-oidc: in TG_AUTH_MODE=oidc the legacy one-time-code path is disabled.
    if get_settings().tg_auth_mode == "oidc":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Code login disabled (TG_AUTH_MODE=oidc). Use Telegram OIDC.",
        )

    code = body.code.strip()
    if not code:
        raise HTTPException(status_code=400, detail="Code is required")

    # One-time codes are bearer credentials and this public endpoint otherwise
    # forwards unlimited guesses to the distribution server.  Throttle locally
    # per source IP before any upstream forwarding; only upstream answers that
    # represent a rejected code count as failures (transport/5xx outages do not).
    import httpx

    from stitch_backend.core.net_boundary import client_ip_for_throttle
    from stitch_backend.domains.security_guard.commands import (
        _clear_step_up_throttle,
        _record_step_up_failure,
        _step_up_locked,
    )

    client_host = client_ip_for_throttle(request)
    throttle_identity = "login-telegram:" + client_host
    if _step_up_locked(throttle_identity):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Telegram code login is temporarily locked after repeated failures",
        )

    try:
        user, entitlements, raw_token, expires_at, tg_admin, tier = await exchange_telegram_code(code)
    except Exception as exc:  # noqa: BLE001 — friendly 401, same as /login
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {403, 404, 409}:
            _record_step_up_failure(throttle_identity)
        _audit_login(
            method="telegram_code",
            outcome="failure",
            username=None,
            client_host=client_host,
            detail={"error": type(exc).__name__},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_map_activation_error(exc),
        ) from exc
    _clear_step_up_throttle(throttle_identity)

    # The shared Telegram exchange core is transport-agnostic (it is also used
    # by command-dispatcher logins), so attach HTTP request device metadata in
    # a small follow-up write instead of changing that command contract.
    try:
        await run_in_session(
            lambda db: auth_service.update_session_metadata(
                db, raw_token, **session_request_metadata(request)
            )
        )
    except Exception as exc:  # noqa: BLE001 — inventory metadata must not fail login
        logger.warning("Could not attach Telegram login session metadata: %s", exc)

    # Sync role + tg_tier from the TG bot's signals (mirror — may demote on next login, intended behavior).
    user = await _sync_role_and_tier(user, tg_admin, tier)
    _audit_login(
        method="telegram_code",
        outcome="success",
        username=user.username,
        user_id=user.id,
        role=user.role,
        client_host=client_host,
    )

    # Set cookie — single source of truth for cookie attributes.
    _set_session_cookie(response, request, raw_token, expires_at)
    return {
        "success": True,
        "user": _user_public(user).model_dump(),
        "entitlements": entitlements,
        "tier": tier,
    }
