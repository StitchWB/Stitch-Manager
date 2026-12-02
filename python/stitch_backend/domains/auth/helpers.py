"""Shared schemas, session helpers, and auth dependencies for the auth routers."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — pydantic resolves annotations at runtime
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request, Response, status
from pydantic import BaseModel

from stitch_backend.config import get_settings
from stitch_backend.domains.auth import service as auth_service

if TYPE_CHECKING:
    from stitch_backend.domains.auth.models import Session, User

#: Cookie name for the session token.
COOKIE_NAME = "stitch_session"


class UserPublic(BaseModel):
    """User object without the password hash — what every endpoint returns."""

    id: int
    username: str
    role: str
    created_at: str
    #: Per-session role preview (only populated by ``/me``); None when inactive.
    preview_role: str | None = None


class LoginResponse(BaseModel):
    user: UserPublic


class SessionPublic(BaseModel):
    """Public inventory view of one login session.

    Never includes the token hash or raw token.  ``current`` is derived by
    comparing the row id with the session that authenticated the request.
    """

    id: int
    user_id: int
    created_at: datetime
    expires_at: datetime
    absolute_expires_at: datetime
    last_seen_at: datetime | None = None
    user_agent: str | None = None
    ip_address: str | None = None
    current: bool = False


def _session_public(session: Session, current_session_id: int | None = None) -> SessionPublic:
    """Build a redacted public session-inventory row."""
    return SessionPublic(
        id=session.id,
        user_id=session.user_id,
        created_at=session.created_at,
        expires_at=session.expires_at,
        absolute_expires_at=auth_service.session_absolute_expiry(session),
        last_seen_at=session.last_seen_at,
        user_agent=session.user_agent,
        ip_address=session.ip_address,
        current=session.id == current_session_id,
    )


def session_request_metadata(request: Request) -> dict[str, str | None]:
    """Extract basic device metadata for a newly created session.

    The IP resolver is the central trusted-proxy-aware network-boundary helper;
    untrusted forwarding headers are never trusted.  Values are truncated here
    as well as at the service layer so oversized headers cannot bloat rows.
    """
    from stitch_backend.core.net_boundary import client_ip_for_throttle

    user_agent = (request.headers.get("user-agent") or "").strip()[:255] or None
    ip_address = (client_ip_for_throttle(request, get_settings()) or "").strip()[:64] or None
    return {"user_agent": user_agent, "ip_address": ip_address}


def _user_public(user: User, preview_role: str | None = None) -> UserPublic:
    """Build the public user object (no password hash).

    ``preview_role`` is only populated by ``/me``; login/setup/telegram
    login responses call this without the argument (defaults to ``None``).
    """
    return UserPublic(
        id=user.id,
        username=user.username,
        role=user.role,
        created_at=user.created_at.isoformat(),
        preview_role=preview_role,
    )


def _set_session_cookie(
    response: Response, request: Request, raw_token: str, expires_at
) -> None:
    """Set the session cookie on *response*.

    ``Secure`` is set when the request scheme is https (or the reverse
    proxy says so via ``X-Forwarded-Proto``); ``SameSite=Lax`` and
    ``HttpOnly`` are always on.  Lax (not Strict) because users arrive
    via cross-site top-level navigations from Telegram (t.me links):
    Strict cookies are withheld on such navigations AND on reloads of
    pages reached that way, which dropped sessions on refresh.  Lax
    still withholds the cookie on cross-site POSTs, so CSRF stays
    covered.

    Single source of truth for session-cookie attributes — every login
    endpoint MUST call this helper (review finding: 4 copy-pasted
    set_cookie blocks drifted into existence and one attribute change
    required touching 5 places).
    """
    secure = request.url.scheme == "https" or request.headers.get(
        "x-forwarded-proto", ""
    ).lower() == "https"
    response.set_cookie(
        key=COOKIE_NAME,
        value=raw_token,
        expires=expires_at,
        path="/",
        httponly=True,
        samesite="lax",
        secure=secure,
    )


def _resolve_raw_token(request: Request) -> str:
    """Extract the raw session token from cookie or ``Authorization: Bearer``."""
    cookie_token = request.cookies.get(COOKIE_NAME)
    if cookie_token:
        return cookie_token
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return ""


async def _current_user_optional(
    request: Request,
) -> tuple[User | None, str | None, str]:
    """Return ``(user, preview_role, raw_token)`` if a valid session is
    present, else ``(None, None, "")``.

    Opens a short-lived DB session — used by the middleware, the ``/me``
    endpoint, ``/my_permissions``, the command dispatcher, and
    :func:`require_role`.  Returns ``raw_token`` so the caller can use it
    for logout / preview updates without re-parsing the request.

    HARD RULE — preview sanitization lives here (single source of truth):
    ``preview_role`` is only honored when the real ``user.role == 'admin'``.
    When a non-admin session has a stale ``preview_role`` (e.g. the user
    was demoted after setting a preview), it is cleared in the DB during
    resolution and ``None`` is returned.  Every consumer thus sees
    sanitized values without each one re-checking.
    """
    raw_token = _resolve_raw_token(request)
    if not raw_token:
        return None, None, ""

    from stitch_backend.database import get_db

    # Shielded lifecycle: request-path session — get_db auto-commits the
    # preview-role clear (when any) and closes through the cancellation-safe
    # chain, so client disconnects can never reach checkin/termination.
    async with get_db() as db:
        user, preview_role = await auth_service.resolve_session_with_preview(
            db, raw_token
        )
        # HARD RULE: preview_role is honored only for real admins; a stale non-admin preview is cleared in the DB here.
        if (
            user is not None
            and preview_role is not None
            and user.role != "admin"
        ):
            await auth_service.set_session_preview_role(db, raw_token, None)
            preview_role = None
        # Detach so the caller can read attributes after the session closes.
        if user is not None:
            db.expunge(user)
    return user, preview_role, raw_token


async def get_current_user(request: Request) -> User:
    """FastAPI dependency: return the authenticated user or raise 401.

    Used by endpoints that require *any* authenticated user.  Returns the
    REAL user (with the real role); callers that need the effective
    (previewed) role should use :func:`_current_user_optional` directly or
    :func:`require_role` (which compares against the effective role).
    """
    user, _preview_role, _raw_token = await _current_user_optional(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return user


async def require_admin_identity(request: Request) -> dict[str, object]:
    """Resolve and require an effective admin identity for legacy direct routes.

    This mirrors the command dispatcher's role boundary, including its two
    intentional local-machine exceptions: auth-disabled single-operator mode
    and an unauthenticated desktop guest both resolve as ``admin`` only over a
    genuine loopback/local transport.  Web guests and non-admin authenticated
    users fail before a mutation or guard
    approval can be created.  The returned dict uses caller-metadata key names
    so security-control handlers can pass it to operator step-up without
    trusting request-body identity fields.
    """
    settings = get_settings()
    from stitch_backend.core.net_boundary import is_local_operator_connection

    local_operator = is_local_operator_connection(request, settings)
    if not settings.auth_enabled:
        if local_operator:
            return {
                "_caller_role": "admin",
                "_caller_user_id": None,
                "_caller_username": None,
                "_caller_telegram_id": None,
            }
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requires role: admin",
        )

    user, preview_role, _raw = await _current_user_optional(request)
    if user is not None:
        effective_role = preview_role or user.role
        if effective_role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Requires role: admin",
            )
        return {
            "_caller_role": effective_role,
            "_caller_user_id": user.id,
            "_caller_username": user.username,
            "_caller_telegram_id": user.telegram_id,
        }

    if settings.desktop_mode and local_operator:
        return {
            "_caller_role": "admin",
            "_caller_user_id": None,
            "_caller_username": None,
            "_caller_telegram_id": None,
        }

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Requires role: admin",
    )


def require_role(role: str):
    """FastAPI dependency factory: require the authenticated user's
    EFFECTIVE role to be *role*.

    The effective role is the previewed role when an admin is previewing,
    otherwise the real role.  So an admin previewing ``'user'`` gets 403
    on admin-only endpoints — that is the intended honest behavior.

    The new ``/preview_role`` endpoint must NOT use this (it checks the
    REAL role directly so an admin can exit a preview).

    Usage::

        @router.post("/users", dependencies=[Depends(require_role("admin"))])
        async def create_user(...): ...
    """
    async def _require_role(request: Request) -> User:
        user, preview_role, _raw = await _current_user_optional(request)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not authenticated",
            )
        effective_role = preview_role or user.role
        if effective_role != role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role: {role}",
            )
        return user

    return _require_role
