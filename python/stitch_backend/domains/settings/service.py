"""Settings service — read/write key-value settings from the ``settings`` table.

The Rust backend stores each setting as a row:
    key: "emailStrategy"   value: "counter_imap"

The ``get_settings`` command reads ALL rows and returns them as a flat JSON
object (camelCase keys).  ``update_settings`` does a batch upsert.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from stitch_backend.domains.settings.models import Setting

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# Matches user-scoped setting keys: "u<uid>:<original_key>"
_USER_KEY_RE = re.compile(r"^u(\d+):(.*)$")


def _user_key(owner_id: int, key: str) -> str:
    """Return the user-scoped key for ``owner_id`` and ``key``."""
    return f"u{owner_id}:{key}"

# ── Type coercion map ─────────────────────────────────────────────────────────
# Keys whose values should be parsed as int / bool / float / json
_INT_KEYS = {
    "imapPort", "count", "passwordLength", "captchaTimeout",
    "verificationCodeTimeout", "oauthCallbackTimeout", "allowAccessWait",
    "pageLoadTimeout", "elementWaitTimeout", "imapPollInterval",
    "delayBetweenAccounts", "checkCreditsIntervalSeconds",
    "tokenRefreshCheckInterval", "tokenRefreshBuffer", "minActiveKiro",
    "minActiveWindsurf", "minActiveTrae",
    # Compression layer (persisted; restored at startup).
    "autoTriggerThreshold",
    # Groups caps (fallback constants live in groups/membership.py).
    "groups.max_per_user", "groups.open.max_members", "groups.max_gated_plugins",
}
_BOOL_KEYS = {
    "proxyEnabled", "proxyRotationEnabled", "addyioEnabled", "addyioAutoDelete",
    "thirtyThreeMailEnabled", "mailtmEnabled", "icloudEnabled", "headless",
    "outlookPoolEnabled", "domainPoolEnabled",
    "autoRotateEnabled", "spoofMachineIdEnabled", "tokenRefreshEnabled",
    "realisticTyping", "humanDelays", "screenshotsOnError", "captchaSoundEnabled",
    "autoReplenishEnabled", "proxyList",
    # Auth policy — admin-controllable login enforcement toggle.
    "auth.enforce_login",
    # HoloNe security toggle (persisted; restored into the service singleton).
    "holone_enabled",
    # Compression layer toggles (persisted; restored at startup).
    "compressionEnabled", "rtkEnabled", "cavemanEnabled",
    "inputCompressionEnabled", "outputCompressionEnabled", "preserveSystemPrompt",
    # AI Gateway one-time startup migration guards (written by startup, not the UI).
    "ai_gateway_migration_v1_done",
    "ai_gateway_desktop_shared_backfill_v1_done",
    # Key-health semantic chat probe — opt-in, default off (key_health domain).
    "keyHealthProbeEnabled",
    # Security guard notification toggles.
    "security.guard.notify_ui", "security.guard.notify_log",
}
_FLOAT_KEYS = {"uiScale", "speedMultiplier"}
_JSON_KEYS = {"customIdePaths", "fleetTargets"}

FLEET_TARGETS_KEY = "fleetTargets"

PASSWORD_MASK = "********"
_PASSWORD_KEYS = {
    "imapPassword", "proxyPassword", "addyioApiToken", "gmailAppPassword",
    "icloudAppPassword", "localChatToken", "security.guard.operator_password_hash",
}
_PASSWORD_KEY_NORMS = {key.lower() for key in _PASSWORD_KEYS}


def _is_password_key(key: str) -> bool:
    """True for a password key in any casing or separator (imapPassword, imap_password)."""
    return key.replace("_", "").replace("-", "").lower() in _PASSWORD_KEY_NORMS


def _parse_value(key: str, raw: str | None) -> Any:
    if raw is None:
        return None
    if key in _BOOL_KEYS:
        return raw.lower() in ("true", "1", "yes")
    if key in _INT_KEYS:
        try:
            return int(raw)
        except (ValueError, TypeError):
            return 0
    if key in _FLOAT_KEYS:
        try:
            return float(raw)
        except (ValueError, TypeError):
            return 0.0
    if key in _JSON_KEYS:
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            # fleetTargets null/absent means "fall back to legacy min_active_*".
            return None if key == FLEET_TARGETS_KEY else {}
    return raw


def _validate_fleet_targets(value: Any) -> dict[str, int] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("fleetTargets must be an object mapping provider id to a non-negative integer")
    cleaned: dict[str, int] = {}
    for provider, target in value.items():
        if (
            not isinstance(provider, str)
            or isinstance(target, bool)
            or not isinstance(target, int)
            or target < 0
        ):
            raise ValueError(
                f"fleetTargets[{provider!r}] must be a non-negative integer"
            )
        cleaned[provider] = target
    return cleaned


def _serialise_value(key: str, value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value) if value is not None else ""


class SettingsService:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def get_all(self, owner_id: int | None = None) -> dict[str, Any]:
        """Return all settings as a flat dict (camelCase keys).

        When ``owner_id`` is given, user-scoped overrides (``u<uid>:<key>``)
        for that user are merged on top of the global keys.  When ``owner_id``
        is ``None`` (desktop), only global keys are returned — byte-identical
        to the pre-multi-user behaviour.
        """
        result = await self._db.execute(select(Setting))
        rows = result.scalars().all()

        data: dict[str, Any] = {}
        user_overrides: dict[str, str] = {}

        for row in rows:
            m = _USER_KEY_RE.match(row.key)
            if m:
                # User-scoped key — only collect if it belongs to owner_id.
                if owner_id is not None and int(m.group(1)) == owner_id:
                    user_overrides[m.group(2)] = row.value or ""
                # Skip other users' keys entirely.
            else:
                data[row.key] = _parse_value(row.key, row.value)

        # Apply user overrides on top of global values.
        for base_key, raw_value in user_overrides.items():
            data[base_key] = _parse_value(base_key, raw_value)

        for key in list(data):
            if _is_password_key(key) and data[key]:
                data[key] = PASSWORD_MASK

        return data

    async def get_raw_value(self, key: str, owner_id: int | None = None) -> Any:
        """Return one unmasked setting value with user-scope precedence.

        ``get_all`` intentionally masks password-class keys for ordinary
        settings snapshots.  Explicit secret-reveal commands need the stored
        plaintext instead, while preserving the same scoping rule: a caller's
        ``u<uid>:<key>`` row wins when present, otherwise the global row is
        used.  Missing keys return ``None``.
        """
        if owner_id is not None:
            scoped = await self._db.get(Setting, _user_key(owner_id, key))
            if scoped is not None:
                return _parse_value(key, scoped.value)

        row = await self._db.get(Setting, key)
        if row is None:
            return None
        return _parse_value(key, row.value)

    async def update(
        self, settings: dict[str, Any], owner_id: int | None = None
    ) -> dict[str, Any]:
        """Batch upsert settings.  Returns the full settings after update.

        When ``owner_id`` is given, writes go to user-scoped keys
        (``u<uid>:<key>``) ONLY — the global row is left untouched.  When
        ``owner_id`` is ``None`` (desktop), writes go to the global key —
        byte-identical to the pre-multi-user behaviour.
        """
        now = datetime.now(UTC).isoformat()
        prefix = f"u{owner_id}:" if owner_id is not None else ""

        for key, value in settings.items():
            if _is_password_key(key) and value == PASSWORD_MASK:
                continue

            if key == FLEET_TARGETS_KEY:
                value = _validate_fleet_targets(value)

            raw = _serialise_value(key, value)
            db_key = f"{prefix}{key}"
            stmt = sqlite_insert(Setting).values(key=db_key, value=raw, updated_at=now)
            stmt = stmt.on_conflict_do_update(
                index_elements=["key"],
                set_={"value": raw, "updated_at": now},
            )
            await self._db.execute(stmt)

        await self._db.flush()
        return await self.get_all(owner_id=owner_id)


# ── Pydantic schemas ──────────────────────────────────────────────────────────

from pydantic import BaseModel, ConfigDict


class GetSettingsRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")


class UpdateSettingsRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    settings: dict[str, Any]
