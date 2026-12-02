"""Telegram-code login commands — exchange a TG-bot code for a local session.

Two commands wired to the command registry:

  - ``login_telegram`` ``{code: str}`` → exchanges the one-time code at the
    distribution server via :class:`ActivationService`, ensures a local
    ``telegram`` user exists (role ``user``; created with a random password
    since login is via TG code, not password), creates a session, and
    returns ``{success, user, entitlements, session_token}``.

    On failure returns ``{success: False, error: str}`` with a
    human-readable error mapped from the server response:

      * 404 → "Code not found"
      * 409 → "Code already used"
      * 403 → "Code revoked"
      * connection error → "Server unreachable"

  - ``get_telegram_status`` (readonly) → ``{activated, entitlements}`` from
    :meth:`ActivationService.load` (for the UI badge).
"""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING, Any

import httpx

from stitch_backend.core.command_registry import register_command
from stitch_backend.core.exceptions import StitchError
from stitch_backend.database import run_in_session
from stitch_backend.domains.auth import service as auth_service
from stitch_backend.domains.auth.roles import ROLE_LEVELS, role_level
from stitch_backend.domains.community.partner_service import upsert_partner_member
from stitch_backend.domains.plugin_distribution.activation import (
    ActivationService,
    ActivationState,
    _opt_int,
    derive_hwid,
)
from stitch_backend.domains.plugin_distribution.config import server_url

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from stitch_backend.domains.auth.models import User

logger = logging.getLogger(__name__)

#: Username + role for the Telegram-code login user.
_TELEGRAM_USERNAME = "telegram"
_TELEGRAM_ROLE = "user"


def _map_activation_error(exc: Exception) -> str:
    """Map a server/transport error to a human-readable string."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status == 404:
            return "Code not found"
        if status == 409:
            return "Code already used"
        if status == 403:
            return "Code revoked"
        return f"Activation failed ({status})"
    if isinstance(exc, (httpx.ConnectError, httpx.RequestError)):
        return "Server unreachable"
    return f"Activation failed: {exc}"


async def _ensure_telegram_user(db: AsyncSession) -> User:
    """Return the local ``telegram`` user, creating it if absent.

    The password is a random 32-byte hex string — login is via TG code, not
    password, so nobody needs to know it.  Telegram provisioning NEVER
    creates the first admin: first-admin creation is reserved for the
    guarded local setup/bootstrap path, so pre-bootstrap Telegram users are
    regular users even when the user table is empty.
    """
    user = await auth_service.get_user_by_username(db, _TELEGRAM_USERNAME)
    if user is not None:
        return user
    random_pw = secrets.token_hex(32)
    return await auth_service.create_user(
        db,
        username=_TELEGRAM_USERNAME,
        password=random_pw,
        role=_TELEGRAM_ROLE,
    )


async def ensure_oidc_user(
    db: AsyncSession, tg_id: int, display_name: str | None
) -> User:
    """Return the local user for Telegram id *tg_id*, creating it if absent.

    The authoritative binding is the ``telegram_id`` column (TG handles
    change; the numeric id does not), so each Telegram account keeps exactly
    one Stitch user row and the Users page shows who is who.  The username
    is the TG display name (*display_name* — handle, else first name, capped
    for defense-in-depth) when free — so the name is visible — with a
    deterministic ``tg_<id>`` fallback.

    Rows created before the column existed (username ``tg_<id>``) are
    ADOPTED: the first OIDC login stamps ``telegram_id`` onto them instead
    of creating a duplicate.  Handle-named rows are NOT adopted: a password
    row whose name happens to equal a TG handle must not be claimable via
    OIDC (privilege-escalation vector flagged in security review — TG
    handles are reusable and guessable).

    HEALING: a row still named ``tg_<id>`` gets renamed to the current
    display name on login when it is free — the row is already bound to this
    telegram_id, so this never touches foreign rows.

    The password is a random 32-byte hex string — login is via OIDC
    ``id_token``, not password.  OIDC provisioning NEVER creates the first
    admin: first-admin creation is reserved for the guarded local
    setup/bootstrap path, so pre-bootstrap OIDC users are regular users even
    when the user table is empty.
    """
    fallback = f"tg_{tg_id}"
    handle = (display_name or "").strip()[:64]

    async def _heal_name(user: User) -> User:
        """Rename a fallback-named row to the display name when free."""
        if not handle or user.username != fallback:
            return user
        clash = await auth_service.get_user_by_username(db, handle)
        if clash is None or clash.id == user.id:
            user.username = handle
            await db.flush()
        return user

    user = await auth_service.get_user_by_telegram_id(db, tg_id)
    if user is not None:
        return await _heal_name(user)

    # Adopt pre-column tg_<id> rows (stable continuity across migration).
    # A fallback-named row already bound to a DIFFERENT Telegram id is a
    # name collision, not the legacy row for this login: returning it would
    # hand the victim the attacker's account (fallback-name squatting).
    fallback_taken = False
    user = await auth_service.get_user_by_username(db, fallback)
    if user is not None:
        if user.telegram_id is None:
            user.telegram_id = tg_id
            await db.flush()
            return await _heal_name(user)
        if user.telegram_id == tg_id:
            return await _heal_name(user)
        fallback_taken = True

    random_pw = secrets.token_hex(32)

    async def _free_username() -> str:
        """Choose the display name or a victim-specific non-colliding fallback."""
        if handle and await auth_service.get_user_by_username(db, handle) is None:
            return handle
        if not fallback_taken and await auth_service.get_user_by_username(db, fallback) is None:
            return fallback
        # Keep the victim's numeric id in the name while walking a bounded
        # deterministic sequence; a heavily squatted sequence falls back to a
        # random suffix so provisioning cannot be deadlocked by pre-created rows.
        for suffix in range(2, 100):
            candidate = f"{fallback}_{suffix}"
            if await auth_service.get_user_by_username(db, candidate) is None:
                return candidate
        return f"{fallback}_{secrets.token_hex(4)}"

    for _attempt in range(8):
        username = await _free_username()
        try:
            return await auth_service.create_user(
                db,
                username=username,
                password=random_pw,
                role=_TELEGRAM_ROLE,
                telegram_id=tg_id,
            )
        except StitchError:
            # Handle raced (taken between the check and the insert) — the
            # racing insert may have bound this telegram_id, in which case the
            # authoritative re-lookup wins.  Otherwise choose the next free
            # victim-specific fallback rather than collapsing onto a squatted row.
            user = await auth_service.get_user_by_telegram_id(db, tg_id)
            if user is not None:
                return user
    raise StitchError("Could not provision Telegram user")


async def _exchange_activation_state(
    state: ActivationState,
) -> tuple[User, list[str], str, Any, bool, str | None]:
    """Turn an activation state into a local user + session.

    Shared core of :func:`exchange_telegram_code` and
    :func:`exchange_telegram_deeplink`: per-TG-user binding, partner
    membership, session creation.  Returns ``(user, entitlements,
    raw_token, expires_at, tg_admin, tier)``.
    """
    tg_admin = state.tg_admin
    tier = state.tier

    async def _op(db: AsyncSession) -> tuple[User, str, Any]:
        # Per-TG-user binding when the activation carries the issuing tg_id
        # (security CRIT fix): each Telegram account gets its own local user.
        # Legacy codes without tg_id fall back to the shared "telegram" user.
        if state.tg_user_id is not None:
            user = await ensure_oidc_user(
                db, state.tg_user_id, getattr(state, "tg_username", None)
            )
        else:
            # Legacy activation without a stable tg_user_id collapses every
            # redeemer onto the SHARED "telegram" identity.  In auth-required
            # (multi-user / VDS) mode that collapse is a privilege-inheritance
            # hole — one legacy activation inherits whatever the shared row
            # accumulated — so it is rejected outright.  Single-user desktop
            # mode (auth not required) keeps accepting legacy codes, but the
            # shared identity never receives role/tier synchronization (see
            # _sync_role_and_tier), so it cannot gain or bequeath admin.
            from stitch_backend.config import get_settings

            if get_settings().auth_required:
                raise StitchError(
                    "This activation code predates per-user Telegram binding and "
                    "is not accepted on this server. Ask the bot for a fresh "
                    "login code."
                )
            user = await _ensure_telegram_user(db)
        # Partner invite (Feature 1): record the (channel, user) membership
        # with the effective role (max of current role and code tier); the
        # role itself is applied by the promote-only tier sync afterwards.
        if state.partner_channel_id:
            granted = state.tier or "user"
            if granted in ROLE_LEVELS and role_level(user.role) > role_level(granted):
                granted = user.role
            await upsert_partner_member(
                db,
                channel_id=state.partner_channel_id,
                user_id=user.id,
                invited_by_tg_id=state.invited_by_tg_id,
                granted_role=granted,
            )
        raw_token, expires_at = await auth_service.create_session(db, user.id)
        return user, raw_token, expires_at

    user, raw_token, expires_at = await run_in_session(_op)
    return user, list(state.entitlements), raw_token, expires_at, tg_admin, tier


async def exchange_telegram_code(code: str) -> tuple[User, list[str], str, Any, bool, str | None]:
    """Activate a one-time code and create a local session.

    Returns ``(user, entitlements, raw_token, expires_at, tg_admin, tier)``.
    ``tg_admin`` is propagated from the activate response so callers
    (``login_telegram`` route, ``cmd_login_telegram`` command) can
    sync the local user's role.  ``tier`` is the tier label from the
    bot's TG_TIER_MAP (None when the tier system is disabled).

    Raises on activation / session failure — callers map the error
    (command: ``{success: False, error}``; auth route: 401 with a
    friendly detail).
    """
    hwid = derive_hwid()
    activation = ActivationService()
    state = await activation.activate(code, hwid)
    return await _exchange_activation_state(state)


async def exchange_telegram_deeplink(
    token: str,
) -> tuple[User, list[str], str, Any, bool, str | None]:
    """Exchange a deep-link token for a local session (auto-login flow).

    Deep-link twin of :func:`exchange_telegram_code`: the bot binds the
    issued one-time code to the token upstream
    (``t.me/<bot>?start=login_<token>``) and the app exchanges the token
    here — no manual code entry.  POSTs ``{token, hwid}`` to the
    distribution server's ``/deeplink/exchange`` and maps the
    ActivateResponse-shaped body into an :class:`ActivationState` (same
    construction as :meth:`ActivationService.activate`).

    Unlike ``activate`` the state is NOT persisted: this is a login
    exchange, not a device activation.

    Raises ``httpx.HTTPStatusError`` on upstream non-200 and
    ``httpx.HTTPError`` on transport failure — the
    ``/api/auth/deeplink/login`` route maps them to 401/429/502/503.
    """
    hwid = derive_hwid()
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{server_url()}/deeplink/exchange",
            json={"token": token, "hwid": hwid},
        )
    resp.raise_for_status()
    body = resp.json()
    state = ActivationState(
        token=body["token"],
        pubkey=body["pubkey"],
        entitlements=list(body.get("entitlements", [])),
        server_url=server_url(),
        tg_admin=bool(body.get("tg_admin", False)),
        tier=body.get("tier") or None,
        tg_user_id=_opt_int(body.get("tg_user_id")),
        tg_username=str(body["tg_username"]) if body.get("tg_username") else None,
        partner_channel_id=(
            str(body["partner_channel_id"]) if body.get("partner_channel_id") else None
        ),
        invited_by_tg_id=_opt_int(body.get("invited_by_tg_id")),
    )
    return await _exchange_activation_state(state)


async def _sync_role_and_tier(user: User, tg_admin: bool, tier: str | None) -> User:
    """Sync the local user's role and tg_tier from the TG bot's signals.

    Role sync rule (promote-only, never demotes):
      - ``tg_admin=True`` → promote to ``'admin'`` only when at least one
        admin already exists.  Telegram must not mint the first admin: that
        transition belongs to the guarded local setup/bootstrap path.
      - Else if ``tier`` is in ROLE_LEVELS and above the current role →
        promote to ``tier`` (subject to the same first-admin rule for the
        ``admin`` tier).
      - Manual role changes via the Users page persist (no demotion on
        the next login).

    ``tg_tier`` is always set to ``tier`` (None when the tier system is
    off) so the Users page can display the source tier.

    SHARED-FALLBACK EXCLUSION: the legacy shared ``telegram`` identity
    (no stable ``telegram_id`` binding) never receives role or tier
    synchronization.  Every legacy-code redeemer collapses onto that one
    row, so mirroring ``tg_admin``/tier onto it would let a single
    privileged legacy activation bequeath admin to every subsequent legacy
    redeemer (privilege inheritance across distinct humans).  The shared
    row therefore stays at whatever role a local admin explicitly assigned
    through the Users page, and upstream signals cannot promote it.

    Returns the (possibly updated) user detached from a fresh session.
    """
    from stitch_backend.domains.auth.roles import ROLE_LEVELS, role_level

    if user.username == _TELEGRAM_USERNAME and user.telegram_id is None:
        return user

    mirror = "admin" if tg_admin else (tier if tier in ROLE_LEVELS else None)

    async def _sync(db: AsyncSession) -> User:
        u = await auth_service.get_user(db, user.id)
        if u is None:
            return user
        if mirror and role_level(mirror) > role_level(u.role):
            if mirror != "admin" or await auth_service.count_admins(db) > 0:
                u.role = mirror
        u.tg_tier = tier
        return u

    return await run_in_session(_sync)


@register_command("login_telegram")
async def cmd_login_telegram(params: dict) -> dict:
    """Exchange a Telegram-bot code for a local session.

    Params: ``{code: str}``.  Returns ``{success, user, entitlements,
    session_token}`` on success or ``{success: False, error: str}`` on
    failure.  The web login flow uses ``POST /api/auth/login_telegram``
    (same core, sets the session cookie); this command stays for the
    desktop command-dispatcher path.
    """
    code = str(params.get("code", "")).strip()
    if not code:
        return {"success": False, "error": "Code is required"}

    try:
        user, entitlements, raw_token, _expires_at, tg_admin, tier = await exchange_telegram_code(code)
    except Exception as exc:  # noqa: BLE001 — surface as command error
        return {"success": False, "error": _map_activation_error(exc)}

    user = await _sync_role_and_tier(user, tg_admin, tier)

    return {
        "success": True,
        "user": {
            "id": user.id,
            "username": user.username,
            "role": user.role,
        },
        "entitlements": entitlements,
        "session_token": raw_token,
    }


@register_command("get_telegram_status", readonly=True)
async def cmd_get_telegram_status(params: dict) -> dict:
    """Return ``{activated, entitlements}`` from the persisted activation."""
    activation = ActivationService()
    state = activation.load()
    if state is None:
        return {"activated": False, "entitlements": []}
    return {"activated": True, "entitlements": list(state.entitlements)}
