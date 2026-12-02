from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from stitch_backend.core.event_bus import event_bus
from stitch_backend.domains.ai_proxy.holone_service import get_holone_service

router = APIRouter(prefix="/holone", tags=["HoloNe Security"])


class HoloneStatusResponse(BaseModel):
    enabled: bool
    mode: str
    rule_count: int
    findings_count: int


class HoloneConfigUpdate(BaseModel):
    enabled: bool = Field(..., description="Enable or disable HoloNe inspection")
    mode: str = Field(..., description="Inspection mode: 'monitor' or 'block'")
    operator_password: str | None = Field(
        None,
        alias="operatorPassword",
        description="Operator step-up proof required when weakening inspection",
    )


def holone_update_weakens_security(
    current_enabled: bool,
    current_mode: str,
    update: HoloneConfigUpdate,
) -> bool:
    """Whether applying *update* lowers the currently enforced HoloNe posture."""
    if not current_enabled:
        return False
    if not update.enabled:
        return True
    return current_mode == "block" and update.mode == "monitor"


@router.get("/status", response_model=HoloneStatusResponse)
async def holone_status() -> HoloneStatusResponse:
    """Get current HoloNe security status."""
    service = get_holone_service()
    return HoloneStatusResponse(
        enabled=service.config.enabled,
        mode=service.config.mode,
        rule_count=service.rule_count,
        findings_count=len(service._findings),
    )


@router.get("/findings")
async def holone_findings():
    """Get last 100 findings with timestamps."""
    service = get_holone_service()
    return {"findings": service.journal_payload() or service.findings}


@router.post("/config")
async def holone_config_update(body: HoloneConfigUpdate, request: Request):
    """Update HoloNe configuration (enabled, mode) and persist it.

    This is an admin security-control mutation.  Lowering the enforced posture
    (disabling inspection or moving block→monitor) additionally requires the
    same operator step-up proof as the security-guard control commands; in
    alarm mode the deferred-action approval is the proof path instead.
    """
    if body.mode not in ("monitor", "block"):
        raise HTTPException(status_code=422, detail="mode must be 'monitor' or 'block'")

    from stitch_backend.api.direct_guard import enforce_direct_guard
    from stitch_backend.domains.auth.helpers import require_admin_identity
    from stitch_backend.domains.security_guard.commands import (
        _verify_security_control_step_up,
    )

    identity = await require_admin_identity(request)
    service = get_holone_service()
    weakening = holone_update_weakens_security(
        service.config.enabled,
        service.config.mode,
        body,
    )
    update_params = body.model_dump(by_alias=True, exclude_none=True)
    await enforce_direct_guard(
        "holone_config_update",
        update_params,
        request=request,
    )
    if weakening:
        await _verify_security_control_step_up({**update_params, **identity})
    service.config.enabled = body.enabled
    service.config.mode = body.mode

    from stitch_backend.database import run_in_session
    from stitch_backend.domains.background_manager.store import load_config, save_config

    async def _persist(session):
        config = await load_config(session)
        updated = config.model_copy(
            update={"holone_enabled": body.enabled, "holone_mode": body.mode}
        )
        await save_config(session, updated)

    await run_in_session(_persist)

    await event_bus.emit(
        "holone.status_changed",
        {
            "enabled": service.config.enabled,
            "mode": service.config.mode,
            "rule_count": service.rule_count,
            "findings_count": len(service._findings),
        },
    )
    return {"enabled": service.config.enabled, "mode": service.config.mode}
