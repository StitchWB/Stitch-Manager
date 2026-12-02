"""Central security audit operator commands.

All query/verify/export surfaces are admin-only and read-only: the audit
plane exposes security-sensitive provenance and must not become an
information-disclosure side channel for non-admin roles.
"""

from __future__ import annotations

from typing import Any

from stitch_backend.core.command_registry import register_command

from .journal import export_ndjson, query_events, verify_chain


@register_command("security_audit_query", readonly=True, admin_only=True)
async def cmd_security_audit_query(params: dict) -> list[dict[str, Any]]:
    """Newest-first filtered query over the central security audit journal."""
    return query_events(
        int(params.get("limit", 100) or 100),
        event_type=params.get("eventType") or None,
        decision=params.get("decision") or None,
        outcome=params.get("outcome") or None,
        actor=params.get("actor") or None,
        command=params.get("command") or None,
        since=params.get("since") or None,
    )


@register_command("security_audit_verify", readonly=True, admin_only=True)
async def cmd_security_audit_verify(params: dict) -> dict[str, Any]:
    """Verify hash-chain integrity of the retained audit journal."""
    return verify_chain()


@register_command("security_audit_export", readonly=True, admin_only=True)
async def cmd_security_audit_export(params: dict) -> dict[str, Any]:
    """Export the audit journal as NDJSON (oldest-first, optionally filtered)."""
    ndjson = export_ndjson(
        event_type=params.get("eventType") or None,
        since=params.get("since") or None,
    )
    return {"format": "ndjson", "content": ndjson, "lines": len(ndjson.splitlines())}
