"""REST API endpoints for the Profiles domain.

Provides clean RESTful routes alongside the legacy RPC commands.
The frontend can migrate to these endpoints incrementally.

Routes (mounted at ``/api/v1/profiles``):
  GET    /fingerprints          — list all fingerprint aliases
  GET    /fingerprints/{email}  — load a fingerprint profile
  POST   /fingerprints/generate — generate a new random fingerprint
  DELETE /fingerprints/{email}  — delete a fingerprint profile

  GET    /settings              — list all settings aliases
  GET    /settings/{alias}      — get profile settings
  PUT    /settings/{alias}      — save profile settings
  DELETE /settings/{alias}      — delete profile settings

  POST   /{alias}/rename/{new}  — rename a profile alias
  POST   /{alias}/export         — export a profile bundle
  POST   /import                 — import a profile bundle
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from stitch_backend.database import get_db

_FingerprintService: type[FingerprintService] | None = None

try:
    from stitch_backend.domains.profiles.fingerprint_service import FingerprintService

    _FingerprintService = FingerprintService
except ImportError:  # open-core: fingerprint profiles are a closed module
    pass
from stitch_backend.domains.profiles.settings_service import ProfileSettingsService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from stitch_backend.domains.profiles.schemas import (
        ProfileSettingsV1,
    )

logger = logging.getLogger(__name__)

profiles_router = APIRouter(prefix="/v1/profiles", tags=["Profiles"])


# ── Fingerprint endpoints ────────────────────────────────────────────────────

def _require_fingerprint_service() -> type[FingerprintService]:
    if _FingerprintService is None:
        raise HTTPException(
            status_code=503,
            detail="fingerprint profiles are not available in this build",
        )
    return _FingerprintService


@profiles_router.get("/fingerprints")
async def list_fingerprints() -> list[str]:
    svc = _require_fingerprint_service()
    aliases: list[str] = svc.list_aliases()
    return aliases


@profiles_router.post("/fingerprints/generate")
async def generate_fingerprint(request: Request) -> dict[str, Any]:
    from stitch_backend.api.direct_guard import enforce_direct_guard

    await enforce_direct_guard("profile_fingerprint_generate", {}, request=request)
    svc = _require_fingerprint_service()
    profile = svc.generate()
    dumped: dict[str, Any] = profile.model_dump(mode="json", by_alias=True)
    return dumped


@profiles_router.get("/fingerprints/{email:path}")
async def load_fingerprint(email: str) -> dict[str, Any] | None:
    svc = _require_fingerprint_service()
    result = svc.load(email)
    if result is None:
        raise HTTPException(status_code=404, detail=f"Profile not found: {email}")
    dumped: dict[str, Any] = result.model_dump(mode="json", by_alias=True)
    return dumped


@profiles_router.delete("/fingerprints/{email:path}")
async def delete_fingerprint(
    email: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    from stitch_backend.api.direct_guard import enforce_direct_guard

    await enforce_direct_guard("profile_fingerprint_delete", {"email": email}, request=request)
    identity = await _identity(request)
    settings_svc = ProfileSettingsService(db)
    if not await settings_svc.can_mutate_profile_alias(
        email,
        owner_id=identity.get("user_id"),
        caller_role=identity.get("role"),
    ):
        # 404 rather than 403: fingerprint/settings aliases must not become an
        # existence oracle for another user's private profile.
        raise HTTPException(status_code=404, detail=f"Profile not found: {email}")
    svc = _require_fingerprint_service()
    svc.delete(email)
    return {"success": True}


# ── Settings endpoints ───────────────────────────────────────────────────────

async def _identity(request: Request) -> dict:
    """Server-resolved caller identity for owner-scoped service calls."""
    from stitch_backend.api.direct_guard import request_caller_identity

    return await request_caller_identity(request)


@profiles_router.get("/settings")
async def list_settings(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> list[str]:
    identity = await _identity(request)
    svc = ProfileSettingsService(db)
    return await svc.list_setting_aliases(owner_id=identity.get("user_id"))


@profiles_router.get("/settings/{alias}")
async def get_settings(
    alias: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any] | None:
    identity = await _identity(request)
    svc = ProfileSettingsService(db)
    record = await svc.get_settings(alias, owner_id=identity.get("user_id"))
    if record is None:
        raise HTTPException(status_code=404, detail=f"Settings not found: {alias}")
    return record.model_dump(mode="json", by_alias=True)


class SaveSettingsBody(BaseModel):
    settings: ProfileSettingsV1


@profiles_router.put("/settings/{alias}")
async def save_settings(
    alias: str,
    body: SaveSettingsBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    from stitch_backend.api.direct_guard import enforce_direct_guard

    await enforce_direct_guard(
        "profile_settings_save",
        {"alias": alias, "settings": body.settings.model_dump(mode="json", by_alias=True)},
        request=request,
    )
    identity = await _identity(request)
    svc = ProfileSettingsService(db)
    await svc.save_settings(
        alias, body.settings,
        owner_id=identity.get("user_id"),
        caller_role=identity.get("role"),
    )
    return {"success": True}


@profiles_router.delete("/settings/{alias}")
async def delete_settings(
    alias: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    from stitch_backend.api.direct_guard import enforce_direct_guard

    await enforce_direct_guard("profile_settings_delete", {"alias": alias}, request=request)
    identity = await _identity(request)
    svc = ProfileSettingsService(db)
    await svc.delete_settings(
        alias,
        owner_id=identity.get("user_id"),
        caller_role=identity.get("role"),
    )
    return {"success": True}


# ── Alias & Bundle endpoints ─────────────────────────────────────────────────

@profiles_router.post("/{old_alias}/rename/{new_alias}")
async def rename_alias(
    old_alias: str,
    new_alias: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    from stitch_backend.api.direct_guard import enforce_direct_guard

    await enforce_direct_guard(
        "profile_alias_rename",
        {"oldAlias": old_alias, "newAlias": new_alias},
        request=request,
    )
    identity = await _identity(request)
    svc = ProfileSettingsService(db)
    await svc.rename_alias(
        old_alias, new_alias,
        owner_id=identity.get("user_id"),
        caller_role=identity.get("role"),
    )
    return {"success": True}


class ExportBody(BaseModel):
    destination_path: str


@profiles_router.post("/{alias}/export")
async def export_bundle(
    alias: str,
    body: ExportBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, bool]:
    from stitch_backend.api.direct_guard import enforce_direct_guard

    await enforce_direct_guard(
        "profile_bundle_export",
        {"alias": alias, "destinationPath": body.destination_path},
        request=request,
    )
    identity = await _identity(request)
    svc = ProfileSettingsService(db)
    await svc.export_bundle(
        alias, body.destination_path,
        owner_id=identity.get("user_id"),
        caller_role=identity.get("role"),
    )
    return {"success": True}


class ImportBody(BaseModel):
    source_path: str
    target_alias: str | None = None
    overwrite: bool = False


@profiles_router.post("/import")
async def import_bundle(
    body: ImportBody,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    from stitch_backend.api.direct_guard import enforce_direct_guard

    await enforce_direct_guard(
        "profile_bundle_import",
        {"sourcePath": body.source_path, "targetAlias": body.target_alias, "overwrite": body.overwrite},
        request=request,
    )
    identity = await _identity(request)
    svc = ProfileSettingsService(db)
    alias = await svc.import_bundle(
        body.source_path, body.target_alias, body.overwrite,
        owner_id=identity.get("user_id"),
        caller_role=identity.get("role"),
    )
    return {"alias": alias}
