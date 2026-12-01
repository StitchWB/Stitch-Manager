"""Security guard operator commands."""

from __future__ import annotations

from typing import Any

from stitch_backend.core.command_registry import register_command

from .service import (
    approve_action,
    clear_events,
    get_config,
    list_approvals,
    list_events,
    reject_action,
    set_config,
)


@register_command("security_guard_status", readonly=True)
async def cmd_security_guard_status(params: dict) -> dict[str, Any]:
    cfg = await get_config()
    return {**cfg, "mode": cfg["mode"].value, "events": len(list_events(500)), "pending": len(list_approvals(500))}


@register_command("security_guard_events", readonly=True, admin_only=True)
async def cmd_security_guard_events(params: dict) -> list[dict[str, Any]]:
    return list_events(int(params.get("limit", 100) or 100))


@register_command("security_guard_set_mode", admin_only=True)
async def cmd_security_guard_set_mode(params: dict) -> dict[str, Any]:
    cfg = await set_config(mode=str(params.get("mode", "monitor")))
    return {**cfg, "mode": cfg["mode"].value}


@register_command("security_guard_update_config", admin_only=True)
async def cmd_security_guard_update_config(params: dict) -> dict[str, Any]:
    cfg = await set_config(
        mode=params.get("mode"),
        notify_ui=params.get("notifyUi"),
        notify_log=params.get("notifyLog"),
        min_severity=params.get("minSeverity"),
    )
    return {**cfg, "mode": cfg["mode"].value}


@register_command("security_guard_clear_events", admin_only=True)
async def cmd_security_guard_clear_events(params: dict) -> dict[str, bool]:
    clear_events()
    return {"success": True}


@register_command("security_guard_pending", readonly=True, admin_only=True)
async def cmd_security_guard_pending(params: dict) -> list[dict[str, Any]]:
    return list_approvals(int(params.get("limit", 100) or 100))


@register_command("security_guard_approve", admin_only=True)
async def cmd_security_guard_approve(params: dict) -> dict[str, Any]:
    record = approve_action(str(params.get("approvalId", "")))
    if record is None:
        raise ValueError("Unknown or already resolved approval id")
    return {"success": True, "approval": record, "retryCommand": True}


@register_command("security_guard_reject", admin_only=True)
async def cmd_security_guard_reject(params: dict) -> dict[str, Any]:
    record = reject_action(str(params.get("approvalId", "")))
    if record is None:
        raise ValueError("Unknown or already resolved approval id")
    return {"success": True, "approval": record}
