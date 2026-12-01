"""Settings command handlers."""

from __future__ import annotations

from stitch_backend.core.command_registry import register_command
from stitch_backend.database import run_in_read_session, run_in_session
from stitch_backend.domains.auth.permissions import ensure_permission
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
    if isinstance(value, dict):
        for key, item in value.items():
            key_s = str(key)
            if key_s == "auth.enforce_login" or key_s.startswith("security.guard."):
                return True
            if _contains_security_control_key(item):
                return True
    elif isinstance(value, list):
        return any(_contains_security_control_key(item) for item in value)
    return False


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


@register_command("update_settings", risk_categories=("control_plane_mutation",))
async def cmd_update_settings(params: dict) -> dict:
    """Update application settings from a key/value object."""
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
