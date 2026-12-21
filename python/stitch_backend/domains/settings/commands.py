"""Settings command handlers."""

from __future__ import annotations

from stitch_backend.core.command_registry import register_command
from stitch_backend.database import run_in_read_session, run_in_session
from stitch_backend.domains.auth.permissions import ensure_permission
from stitch_backend.domains.settings.security_keys import settings_contain_security_control_key
from stitch_backend.domains.settings.service import SettingsService


def redact_settings_for_caller(settings: dict, params: dict) -> dict:
    """Mask nested credential material for non-admin callers.

    Settings values are not always scalar: proxy configuration is stored as a
    JSON string containing per-proxy passwords and management API keys.  The
    flat password-key mask in SettingsService cannot see inside that JSON, so
    command/bootstrap responses must apply the recursive output redactor.
    """
    if params.get("_caller_role") == "admin":
        return settings
    from stitch_backend.domains.security_guard.redaction import redact_secret_data

    redacted = redact_secret_data(settings)
    return redacted if isinstance(redacted, dict) else settings


def _contains_security_control_key(value) -> bool:
    """Compatibility wrapper around the canonical shared key predicate."""
    return settings_contain_security_control_key(value)


async def _ensure_secret_reveal_admin(params: dict) -> None:
    """Defense-in-depth admin check for non-HTTP command invocations."""
    from fastapi import HTTPException, status

    from stitch_backend.config import get_settings

    if not get_settings().auth_enabled:
        return
    if params.get("_caller_role") == "admin":
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Secret reveal requires admin role",
    )


@register_command("get_settings", readonly=True)
async def cmd_get_settings(params: dict) -> dict:
    """Return all application settings (secret fields masked)."""
    await ensure_permission(params, "section.settings")
    owner_id = params.get("_caller_user_id")

    async def _op(session):
        svc = SettingsService(session)
        return await svc.get_all(owner_id=owner_id)

    settings = await run_in_read_session(_op)
    return redact_settings_for_caller(settings, params)


@register_command(
    "reveal_setting",
    readonly=True,
    admin_only=True,
    risk_categories=("secret_access",),
    approval_class="once",
)
async def cmd_reveal_setting(params: dict) -> dict:
    """Reveal one stored setting value after explicit secret-access approval.

    ``get_settings`` masks password-class values in normal snapshots.  This
    command is the narrow, auditable exception used by operator UI reveal
    affordances.  User-scoped rows (``u<uid>:<key>``) take precedence over
    global rows exactly like the ordinary settings read path.
    """
    await _ensure_secret_reveal_admin(params)
    await ensure_permission(params, "section.settings")
    key = params.get("key")
    if not isinstance(key, str) or not key.strip():
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="reveal_setting requires a non-empty key",
        )
    key = key.strip()
    from stitch_backend.domains.settings.service import _is_password_key

    if not _is_password_key(key):
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="reveal_setting is restricted to password-class keys",
        )
    owner_id = params.get("_caller_user_id")

    async def _op(session):
        svc = SettingsService(session)
        return await svc.get_raw_value(key, owner_id=owner_id)

    value = await run_in_read_session(_op)
    return {"key": key, "value": value}


@register_command("update_settings")
async def cmd_update_settings(params: dict) -> dict:
    """Update application settings from a key/value object.

    Security risk is intentionally dynamic rather than declarative: ordinary
    batch-upsert patches are not control-plane mutations, while patches whose
    keys touch the canonical security-control set (guard/auth plus HoloNe and
    compression enforcement controls) remain protected by policy classification
    plus this operator step-up check.
    """
    await ensure_permission(params, "section.settings")
    settings = params.get("settings", params)
    if _contains_security_control_key(settings):
        from stitch_backend.domains.security_guard.commands import _verify_security_control_step_up

        await _verify_security_control_step_up(params)
    owner_id = params.get("_caller_user_id")

    async def _op(session):
        svc = SettingsService(session)
        return await svc.update(settings, owner_id=owner_id)

    return await run_in_session(_op)
