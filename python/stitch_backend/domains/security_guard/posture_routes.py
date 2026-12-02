"""Admin-only REST access to the machine-readable deployment posture."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from stitch_backend.config import get_settings
from stitch_backend.core.security_posture import build_security_posture
from stitch_backend.domains.auth.helpers import require_admin_identity

router = APIRouter(prefix="/security", tags=["Security"])


@router.get("/posture")
async def get_deployment_security_posture(request: Request) -> dict[str, Any]:
    """Return effective posture without exposing secrets or secret-bearing config."""
    await require_admin_identity(request)
    return await build_security_posture(get_settings())
