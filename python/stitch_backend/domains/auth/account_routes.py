"""Account lifecycle + session endpoints: setup, logout, policy, me, preview_role."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — pydantic resolves annotations at runtime
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from stitch_backend.config import get_settings
from stitch_backend.core.exceptions import StitchError
from stitch_backend.database import run_in_session
from stitch_backend.domains.auth import service as auth_service
from stitch_backend.domains.auth.helpers import (
    COOKIE_NAME,
    LoginResponse,
    SessionPublic,
    UserPublic,
    _current_user_optional,
    _resolve_raw_token,
    _session_public,
    _set_session_cookie,
    _user_public,
    get_current_user,
    require_role,
    session_request_metadata,
)
from stitch_backend.domains.auth.roles import SELECTABLE_ROLES

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


class PreviewRoleRequest(BaseModel):
    """Body for POST /api/auth/preview_role — set or clear the role preview.

    ``role`` is optional/nullable.  ``null`` clears the preview.  ``'admin'``
    also clears the preview (an admin cannot preview as admin — that would
    be a no-op).  Any other value must be one of SELECTABLE_ROLES (validated
    by the pattern).  Unknown strings → 422.
    """

    role: str | None = Field(
        default=None,
        pattern="^(" + "|".join(SELECTABLE_ROLES) + ")$",
    )


class SetupRequest(BaseModel):
    """Body for POST /api/auth/setup — creates the first admin."""

    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)
    operator_password: str | None = Field(default=None, alias="operatorPassword")
    setup_token: str | None = Field(default=None, alias="setupToken")


def _is_loopback_setup_client(request: Request) -> bool:
    """True only when the setup caller is a genuine local client.

    Delegates to the central transport-boundary helper: the direct TCP peer
    must be loopback, forwarding headers from an untrusted peer fail closed,
    and forwarded client metadata is considered only when the peer is inside
    ``STITCH_TRUSTED_PROXY_CIDRS``.  This covers 127.0.0.0/8, ``::1`` and
    IPv4-mapped ``::ffff:127.x`` peers.

    Residual (documented): a reverse proxy that strips/overwrites XFF makes
    remote clients indistinguishable from direct local ones.  Proxied
    deployments must configure truthful forwarding plus
    ``STITCH_TRUSTED_PROXY_CIDRS``, use ``STITCH_SETUP_TOKEN``, or disable
    remote setup altogether and use the ``create-admin`` CLI over SSH.
    """
    from stitch_backend.core.net_boundary import is_local_operator_connection

    return is_local_operator_connection(request, get_settings())


class PolicyRequest(BaseModel):
    """Body for POST /api/auth/policy — admin-controllable login enforcement."""

    enforce_login: bool
    operator_password: str | None = Field(default=None, alias="operatorPassword")


class PolicyResponse(BaseModel):
    enforce_login: bool


@router.post("/setup", response_model=LoginResponse, status_code=status.HTTP_201_CREATED)
async def setup(
    body: SetupRequest,
    request: Request,
    response: Response,
) -> LoginResponse:
    """Create the first admin user when no admin exists; 403 otherwise.

    This is the unauthenticated bootstrap endpoint.  Historically it required
    a completely empty user table; Telegram/OIDC provisioning may now create
    non-admin pre-bootstrap users, so the security boundary is ``no admin``
    rather than ``no users``.  On success it sets a session cookie (same as
    login) so the caller is immediately authenticated as the new admin.
    """
    settings = get_settings()
    if not settings.auth_enabled:
        # Auth is off — no setup needed.  Return a synthetic user like login.
        return LoginResponse(
            user=UserPublic(id=0, username="", role="user", created_at="")
        )

    # Network boundary (fail-closed): first-admin setup is an unauthenticated
    # takeover race on network-reachable instances — whoever hits it first
    # owns the only admin.  It is therefore loopback-only (the desktop
    # first-run UX is always local) unless the operator configured an
    # out-of-band bootstrap token (STITCH_SETUP_TOKEN) and the caller
    # presents it.  With no token configured there is no remote setup path
    # at all; the operator uses ``stitch create-admin`` over SSH instead.
    # This check runs before any proof verification so remote attackers
    # cannot even interact with the proof throttle.
    if not _is_loopback_setup_client(request):
        import hmac as _hmac

        presented = body.setup_token or request.headers.get("x-setup-token") or ""
        expected = settings.setup_token
        if not expected or not presented or not _hmac.compare_digest(presented, expected):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "First-admin setup is loopback-only on network-reachable "
                    "instances. Configure STITCH_SETUP_TOKEN out-of-band and "
                    "provide it as setupToken/X-Setup-Token, or run "
                    "'stitch create-admin' on the host."
                ),
            )

    # If a dedicated operator proof has already been configured, it is the
    # only acceptable proof for first-admin bootstrap.  Otherwise an agent on a
    # zero-user install could create an attacker-controlled admin and use that
    # account password to approve its own security-guard actions.  Verify it
    # BEFORE guard enforcement: unauthenticated invalid attempts must not be
    # able to flood/starve the approval inbox in alarm mode.
    from stitch_backend.domains.security_guard.commands import (
        _OPERATOR_PASSWORD_KEY,
        _operator_password_hash,
        _verify_operator_step_up,
    )

    stored_operator_hash = await _operator_password_hash()
    seed_operator_password = False
    if stored_operator_hash is None and body.operator_password is not None:
        # Zero-state bootstrap usability: with no dedicated operator proof
        # configured yet, an explicitly supplied operatorPassword seeds the
        # dedicated store atomically with first-admin creation.  This is the
        # only HTTP path that can seed it — zero-state bootstrap through
        # security_guard_set_operator_password is closed on the network API
        # (unauthenticated desktop-admin-attributed callers merely
        # self-attest operatorInitiated).  Validation happens up-front so a
        # too-short secret never creates the admin and then fails.
        if len(body.operator_password) < 8:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Operator password must contain at least 8 characters",
            )
        seed_operator_password = True
    if stored_operator_hash is not None:
        # Setup is unauthenticated, so attribute its proof attempts to a
        # dedicated persistent bucket.  This reuses the interprocess operator
        # step-up throttle without letting a successful bootstrap erase the
        # throttle evidence of ordinary approval callers in the global bucket.
        try:
            await _verify_operator_step_up(
                {
                    "operatorPassword": body.operator_password,
                    "_caller_username": "setup-bootstrap",
                }
            )
        except ValueError as exc:
            detail = str(exc)
            if "locked" not in detail:
                detail = "Dedicated operator password is required for first-admin setup"
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=detail,
            ) from exc

    # First-admin creation is a security boundary transition, not an ordinary
    # public signup.  Route it through the same guard journal/defer machinery
    # as other control-plane user mutations even though this endpoint is
    # intentionally unauthenticated on a zero-user install.
    import hashlib

    from stitch_backend.api.direct_guard import enforce_direct_guard

    await enforce_direct_guard(
        "auth_user_create",
        {
            "username": body.username,
            "role": "admin",
            "firstAdminSetup": True,
            # Bind the exact credential bytes without placing the password in
            # the guard journal or approval-review surface.
            "passwordSha256": hashlib.sha256(body.password.encode("utf-8")).hexdigest(),
        },
        request=request,
    )

    async def _op(session: AsyncSession):
        admin_count = await auth_service.count_admins(session)
        if admin_count > 0:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Setup is only allowed when no admin exists",
            )
        user = await auth_service.create_user(
            session, username=body.username, password=body.password, role="admin"
        )
        if seed_operator_password:
            # Atomically seed the dedicated operator approval password in the
            # same transaction as the first admin.  This is an explicit
            # operator-chosen secret — NOT a silent copy of the account
            # password (which stays forbidden per the comment below).
            from stitch_backend.domains.auth.service import hash_password
            from stitch_backend.domains.settings.service import SettingsService

            await SettingsService(session).update(
                {_OPERATOR_PASSWORD_KEY: hash_password(body.operator_password or "")}
            )
        # Do not copy the first admin password into the dedicated security
        # operator-proof store.  That bootstrap credential was supplied for
        # authentication over an unauthenticated setup path; silently turning
        # it into a long-lived approval secret would make later account-password
        # rotation ineffective and would hide the trust boundary from the user.
        # Operator proof is either the live account password verified against
        # the current user row, or a dedicated approval password configured
        # explicitly in the security-guard UI.
        raw_token, expires_at = await auth_service.create_session(
            session, user.id, **session_request_metadata(request)
        )
        return user, raw_token, expires_at

    try:
        user, raw_token, expires_at = await run_in_session(_op)
    except StitchError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=exc.detail,
        ) from exc

    _set_session_cookie(response, request, raw_token, expires_at)
    return LoginResponse(user=_user_public(user))


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict[str, bool]:
    """Clear the session cookie and delete the session row."""
    settings = get_settings()
    # Always clear the cookie, even if auth is off or no session exists.
    response.delete_cookie(key=COOKIE_NAME, path="/")
    if not settings.auth_enabled:
        return {"success": True}

    raw_token = _resolve_raw_token(request)
    if raw_token:
        await run_in_session(lambda db: auth_service.delete_session(db, raw_token))
    return {"success": True}


class RefreshResponse(BaseModel):
    """Result of POST /api/auth/refresh.

    ``session_token`` is populated only for bearer-token clients when rotation
    actually occurred.  Cookie clients never receive the raw token in JSON:
    their rotated token travels exclusively in the HttpOnly Set-Cookie header.
    """

    success: bool
    session_id: int
    expires_at: datetime
    absolute_expires_at: datetime
    rotated: bool
    session_token: str | None = None


@router.post("/refresh", response_model=RefreshResponse)
async def refresh_session(request: Request, response: Response) -> RefreshResponse:
    """Refresh the current session and rotate its bearer token when due.

    This endpoint is intentionally explicit rather than rotating transparently
    on every API call: token rotation must update the client credential, which
    ordinary endpoint responses cannot safely coordinate across concurrent
    requests/tabs.  The frontend keepalive calls this endpoint, so active
    browser sessions receive both sliding-expiry renewal and interval-based
    rotation without weakening the absolute maximum lifetime.
    """
    user, _preview, raw_token = await _current_user_optional(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    result = await run_in_session(
        lambda db: auth_service.refresh_session(db, raw_token)
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    session, new_raw_token = result

    # Re-issue the cookie only for cookie-authenticated callers.  Pure bearer
    # clients must not silently become cookie clients (the cookie would then
    # take precedence over Authorization on later requests and blur which
    # credential was actually revoked/rotated).
    cookie_present = bool(request.cookies.get(COOKIE_NAME))
    if cookie_present:
        cookie_token = new_raw_token or raw_token
        _set_session_cookie(response, request, cookie_token, session.expires_at)

    # Bearer clients cannot consume Set-Cookie.  Return the replacement token
    # only when the presented credential actually came from Authorization:
    # a browser/XSS caller using the ambient cookie cannot use this endpoint
    # to turn an HttpOnly cookie into readable token material.
    auth_header = request.headers.get("authorization", "")
    bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    used_bearer = not cookie_present and bearer_token == raw_token
    return RefreshResponse(
        success=True,
        session_id=session.id,
        expires_at=session.expires_at,
        absolute_expires_at=auth_service.session_absolute_expiry(session),
        rotated=new_raw_token is not None,
        session_token=new_raw_token if used_bearer and new_raw_token else None,
    )


@router.get("/sessions", response_model=list[SessionPublic])
async def list_my_sessions(request: Request) -> list[SessionPublic]:
    """List live sessions owned by the current user.

    This is deliberately ownership-scoped for non-admins.  Administrators use
    the admin inventory endpoint below for a specific user's sessions.
    """
    user, _preview, raw_token = await _current_user_optional(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    async def _op(db: AsyncSession):
        current = await auth_service.get_session_by_token(db, raw_token)
        rows = await auth_service.list_sessions_for_user(db, user.id)
        return rows, current.id if current is not None else None

    rows, current_id = await run_in_session(_op)
    return [_session_public(row, current_id) for row in rows]


@router.post("/sessions/revoke_others")
async def revoke_other_sessions(request: Request) -> dict[str, int | bool]:
    """Revoke every session owned by the current user except this one."""
    user, _preview, raw_token = await _current_user_optional(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    revoked = await run_in_session(
        lambda db: auth_service.delete_other_sessions(db, user.id, raw_token)
    )
    return {"success": True, "revoked": revoked}


@router.delete("/sessions/{session_id}")
async def revoke_session(
    session_id: int,
    request: Request,
    response: Response,
) -> dict[str, bool]:
    """Revoke one session.

    Ownership/authorization rule: users may revoke their own sessions; an
    effective admin may revoke any session.  A non-admin probing somebody
    else's session id receives the same 404 as a missing row (no inventory
    enumeration).  Effective role is used so an admin previewing a lower role
    honestly loses admin-only revocation power during the preview.
    """
    user, preview_role, raw_token = await _current_user_optional(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    effective_role = preview_role or user.role

    async def _op(db: AsyncSession) -> bool:
        target = await auth_service.get_session_by_id(db, session_id)
        if target is None or (
            target.user_id != user.id and effective_role != "admin"
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Session not found",
            )
        current = await auth_service.get_session_by_token(db, raw_token)
        current_id = current.id if current is not None else None
        await auth_service.delete_session_by_id(db, session_id)
        return target.id == current_id

    revoked_current = await run_in_session(_op)
    if revoked_current:
        response.delete_cookie(key=COOKIE_NAME, path="/")
    return {"success": True, "current": revoked_current}


@router.get(
    "/users/{user_id}/sessions",
    response_model=list[SessionPublic],
    dependencies=[Depends(require_role("admin"))],
)
async def list_user_sessions(user_id: int, request: Request) -> list[SessionPublic]:
    """List live sessions for a specific user (effective-admin only)."""
    _user, _preview, raw_token = await _current_user_optional(request)

    async def _op(db: AsyncSession):
        target = await auth_service.get_user(db, user_id)
        if target is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"User not found: {user_id}",
            )
        current = await auth_service.get_session_by_token(db, raw_token)
        rows = await auth_service.list_sessions_for_user(db, user_id)
        return rows, current.id if current is not None else None

    rows, current_id = await run_in_session(_op)
    return [_session_public(row, current_id) for row in rows]


@router.post(
    "/policy",
    response_model=PolicyResponse,
    dependencies=[Depends(require_role("admin"))],
)
async def set_policy(body: PolicyRequest, request: Request, current_user=Depends(get_current_user)) -> PolicyResponse:
    """Persist the ``enforce_login`` login-enforcement policy.  Admin-only.

    Turning ``enforce_login`` OFF does NOT invalidate the admin's session —
    the session row stays in the DB and the cookie stays valid.  The
    middleware simply stops gating ``/api/*`` (because ``required`` flips
    to ``False`` when ``auth_required`` is also ``False``), so the admin
    stays logged in and can flip it back on later.

    Non-admin → 403 (via :func:`require_role`).  Unauthenticated → 401
    (via :func:`get_current_user` inside :func:`require_role`).
    """
    from stitch_backend.api.direct_guard import enforce_direct_guard

    await enforce_direct_guard(
        "auth_policy_update",
        {"enforce_login": body.enforce_login},
        request=request,
    )
    from stitch_backend.domains.security_guard.commands import _verify_security_control_step_up

    try:
        await _verify_security_control_step_up({
            "operatorPassword": body.operator_password,
            "_caller_user_id": current_user.id,
        })
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    result = await run_in_session(
        lambda db: auth_service.set_enforce_login(db, body.enforce_login)
    )
    return PolicyResponse(enforce_login=result)


@router.get("/me", response_model=UserPublic)
async def me(request: Request) -> UserPublic:
    """Return the currently authenticated user, or 401.

    ``role`` is always the REAL stored role.  ``preview_role`` is the
    per-session role preview (NULL when no preview is active or the
    caller is not an admin).  An admin previewing ``'user'`` sees
    ``role='admin'`` and ``preview_role='user'``.
    """
    user, preview_role, _raw = await _current_user_optional(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return _user_public(user, preview_role)


@router.post("/preview_role")
async def set_preview_role(
    body: PreviewRoleRequest, request: Request
) -> dict[str, bool | str | None]:
    """Set or clear the per-session role preview (admin only, REAL role).

    An admin can preview the app as another role: the previewed role is
    stored on the SESSION row and becomes the EFFECTIVE role for all
    authorization decisions (permission matrix, tier gating, admin_only
    commands, admin REST endpoints), while the real role stays unchanged.

    Contract:

      - Auth disabled → 400 ``{"detail": "Auth is disabled"}``.
      - No session → 401.
      - Real (stored) user role != 'admin' → 403
        ``{"detail": "Requires role: admin"}``.
      - ``role == 'admin'`` or ``role == null`` → clears the preview
        (stores NULL).
      - Unknown role string → 422 (pydantic pattern validation).
      - Success → 200 ``{"success": true, "preview_role": <stored or null>}``.

    This endpoint checks the REAL role directly (never via
    :func:`require_role` / effective role) so an admin previewing ``'user'``
    can still exit the preview.
    """
    settings = get_settings()
    if not settings.auth_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Auth is disabled",
        )

    user, _preview, raw_token = await _current_user_optional(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    # REAL role check — never the effective (previewed) role, so an admin previewing 'user' can still exit.
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requires role: admin",
        )

    # 'admin' or null → clear the preview (store NULL); an admin cannot preview as admin (no-op).
    stored: str | None = None if body.role is None or body.role == "admin" else body.role

    updated = await run_in_session(
        lambda db: auth_service.set_session_preview_role(db, raw_token, stored)
    )
    if not updated:
        # Session vanished between resolution and write — treat as 401.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    return {"success": True, "preview_role": stored}
