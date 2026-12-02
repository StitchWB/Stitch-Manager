"""Profile command handlers — registered via ``@register_command``.

Thin adapters that parse request dicts → Pydantic DTOs and delegate to
``FingerprintService`` (file-based) or ``ProfileSettingsService`` (DB-backed).

Commands registered here:
  - generate_profile_rust
  - get_or_create_profile_rust
  - load_profile_rust
  - save_profile_rust
  - delete_profile_rust
  - list_profiles_rust
  - rename_profile_alias_rust
  - export_profile_bundle_rust
  - import_profile_bundle_rust
  - get_profile_settings_rust
  - save_profile_settings_rust
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

import logging
from typing import Any, cast

from stitch_backend.core.command_decorator import command
from stitch_backend.core.command_registry import register_command
from stitch_backend.core.exceptions import ProfileError
from stitch_backend.database import run_in_read_session, run_in_session

_FingerprintService: type[FingerprintService] | None = None

try:
    from stitch_backend.domains.profiles.fingerprint_service import FingerprintService

    _FingerprintService = FingerprintService
except ImportError:  # open-core: fingerprint profiles are a closed module
    pass
from stitch_backend.domains.profiles.schemas import (
    DeleteProfileRequest,
    ExportBundleRequest,
    GetOrCreateProfileRequest,
    GetProfileSettingsRequest,
    ImportBundleRequest,
    LoadProfileRequest,
    RenameProfileRequest,
    SaveProfileRequest,
    SaveProfileSettingsRequest,
)
from stitch_backend.domains.profiles.settings_service import ProfileSettingsService

logger = logging.getLogger(__name__)


def _parse(model_cls, params: dict):
    """Instantiate a Pydantic model, tolerating camelCase *and* snake_case."""
    return model_cls.model_validate(params)


def _caller_uid(params: dict) -> int | None:
    """Extract the caller's user ID (None when auth disabled / desktop)."""
    return params.get("_caller_user_id")


# ═════════════════════════════════════════════════════════════════════════════
# Fingerprint Profile Commands (file-based)
# ═════════════════════════════════════════════════════════════════════════════


def _require_fingerprint_service():
    if _FingerprintService is None:
        raise ProfileError("fingerprint profiles are not available in this build")
    return _FingerprintService


@register_command("generate_profile_rust")
async def cmd_generate_profile(params: dict) -> Any:
    return _require_fingerprint_service().generate()


@register_command("get_or_create_profile_rust")
async def cmd_get_or_create_profile(params: dict) -> Any:
    req = _parse(GetOrCreateProfileRequest, params)
    return _require_fingerprint_service().get_or_create(req.email)


@register_command("load_profile_rust")
async def cmd_load_profile(params: dict) -> Any:
    req = _parse(LoadProfileRequest, params)
    result = _require_fingerprint_service().load(req.email)
    if result is None:
        return None
    return result


@register_command("save_profile_rust")
async def cmd_save_profile(params: dict) -> dict:
    req = _parse(SaveProfileRequest, params)
    _require_fingerprint_service().save(req.email, req.profile)
    return {"success": True}


@command("delete_profile_rust")
async def cmd_delete_profile(db: AsyncSession, params: dict) -> dict:
    req = _parse(DeleteProfileRequest, params)
    owner_id = _caller_uid(params)
    caller_role = params.get("_caller_role")
    if "_caller_user_id" not in params and "_caller_role" not in params:
        # A completely unattributed in-process call is the legacy trusted
        # operator surface.  Network/invoke calls always carry server-resolved
        # caller keys (even when their values are None), so remote guests cannot
        # use this compatibility branch.
        caller_role = "admin"

    svc = ProfileSettingsService(db)
    # Authorize against the owner-tracked settings row BEFORE touching the
    # legacy fingerprint file.  Fingerprint files pre-date owner metadata and
    # are global on disk, so deleting one first would turn mere visibility of
    # another user's/shared alias into a cross-user destructive primitive.
    visible_settings = await svc.get_settings(req.email, owner_id=owner_id)
    settings_deleted = await svc.delete_settings(
        req.email,
        owner_id=owner_id,
        caller_role=caller_role,
    )

    # Fingerprint-only aliases have no owner metadata anywhere.  In the
    # legacy/auth-disabled desktop mode they remain operator state; in
    # multi-user mode only an admin may remove them.  When an owner-tracked
    # row existed and was deleted, the corresponding fingerprint is part of
    # that same alias and is removed with it.
    may_delete_unowned_fingerprint = caller_role == "admin"
    if _FingerprintService is not None and (
        settings_deleted
        or (visible_settings is None and may_delete_unowned_fingerprint)
    ):
        _FingerprintService.delete(req.email)

    return {"success": True}


@register_command("list_profiles_rust", readonly=True)
async def cmd_list_profiles(params: dict) -> list[str]:
    """List known profile aliases.

    The registry of record is the ``profile_settings`` table; fingerprint
    JSON files remain a legacy source so existing installs keep their
    profiles visible.
    """
    owner_id = _caller_uid(params)

    async def _op(session):
        svc = ProfileSettingsService(session)
        return await svc.list_setting_aliases(owner_id=owner_id)

    db_aliases = await run_in_read_session(_op)
    seen = {a.lower() for a in db_aliases}
    file_aliases = _FingerprintService.list_aliases() if _FingerprintService else []
    return list(db_aliases) + [
        a for a in file_aliases if a.lower() not in seen
    ]


# ═════════════════════════════════════════════════════════════════════════════
# Profile Settings Commands (DB-backed)
# ═════════════════════════════════════════════════════════════════════════════


@command("get_profile_settings_rust")
async def cmd_get_profile_settings(db: AsyncSession, params: dict) -> Any:
    req = _parse(GetProfileSettingsRequest, params)
    owner_id = _caller_uid(params)

    svc = ProfileSettingsService(db)
    return await svc.get_settings(req.alias, owner_id=owner_id)


@command("save_profile_settings_rust")
async def cmd_save_profile_settings(db: AsyncSession, params: dict) -> dict:
    req = _parse(SaveProfileSettingsRequest, params)
    owner_id = _caller_uid(params)

    svc = ProfileSettingsService(db)
    await svc.save_settings(
        req.alias, req.settings, owner_id=owner_id,
        caller_role=params.get("_caller_role"),
    )

    return {"success": True}


# ═════════════════════════════════════════════════════════════════════════════
# Alias & Bundle Commands
# ═════════════════════════════════════════════════════════════════════════════


@command("rename_profile_alias_rust")
async def cmd_rename_profile_alias(db: AsyncSession, params: dict) -> dict:
    req = _parse(RenameProfileRequest, params)
    owner_id = _caller_uid(params)

    svc = ProfileSettingsService(db)
    await svc.rename_alias(
        req.current_alias, req.next_alias, owner_id=owner_id,
        caller_role=params.get("_caller_role"),
    )

    return {"success": True}


@command(
    "export_profile_bundle_rust",
    risk_categories=("secret_access", "control_plane_mutation"),
    approval_class="once",
)
async def cmd_export_profile_bundle(db: AsyncSession, params: dict) -> dict:
    req = _parse(ExportBundleRequest, params)

    svc = ProfileSettingsService(db)
    await svc.export_bundle(
        req.alias, req.destination_path,
        owner_id=_caller_uid(params),
        caller_role=params.get("_caller_role"),
    )

    return {"success": True}


@register_command(
    "import_profile_bundle_rust",
    risk_categories=("secret_access", "control_plane_mutation"),
    approval_class="once",
)
async def cmd_import_profile_bundle(params: dict) -> str:
    """Import profile bundle and return alias as str."""
    req = _parse(ImportBundleRequest, params)
    owner_id = _caller_uid(params)

    async def _op(session):
        svc = ProfileSettingsService(session)
        alias = await svc.import_bundle(
            req.source_path, req.target_alias, req.overwrite,
            owner_id=owner_id,
            caller_role=params.get("_caller_role"),
        )
        return cast("str", alias)

    alias = await run_in_session(_op)
    return cast("str", alias)
