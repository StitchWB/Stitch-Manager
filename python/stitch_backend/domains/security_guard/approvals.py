"""Deferred approval queue for high-risk guard decisions.

The queue deliberately stores only hashes and redacted parameter summaries.  An
approval authorizes the exact command + canonical parameter tuple for the same
caller role; it never stores or re-exposes credential material.
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

from stitch_backend.config import _app_data_dir

from .policy import Assessment, compact_params

_MAX_PENDING = 200
_MAX_APPROVED = 500
_LOCK = threading.RLock()


def _state_path() -> Path:
    path = _app_data_dir() / "stitch-manager"
    path.mkdir(parents=True, exist_ok=True)
    return path / "security-guard-approvals.json"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_params(params: dict[str, Any]) -> str:
    stripped = {key: value for key, value in params.items() if not str(key).startswith("_caller_")}
    try:
        return json.dumps(stripped, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    except Exception:
        return repr(sorted(stripped.items()))


def action_fingerprint(command: str, params: dict[str, Any], caller_role: str | None) -> str:
    material = json.dumps(
        {
            "command": command,
            "callerRole": caller_role or "guest",
            "callerUserId": params.get("_caller_user_id"),
            "params": _canonical_params(params),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _empty_state() -> dict[str, dict[str, dict[str, Any]]]:
    return {"pending": {}, "approved": {}, "rejected": {}}


def _read_state() -> dict[str, dict[str, dict[str, Any]]]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return _empty_state()
    state = _empty_state()
    for key in state:
        value = raw.get(key)
        if isinstance(value, dict):
            state[key] = {str(k): v for k, v in value.items() if isinstance(v, dict)}
    return state


def _write_state(state: dict[str, dict[str, dict[str, Any]]]) -> None:
    path = _state_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
    tmp.replace(path)


def _prune_oldest(records: dict[str, dict[str, Any]], limit: int) -> None:
    if len(records) <= limit:
        return
    ordered = sorted(records, key=lambda key: str(records[key].get("createdAt") or records[key].get("approvedAt") or ""))
    for key in ordered[: len(records) - limit]:
        records.pop(key, None)


def queue_pending(
    command: str,
    params: dict[str, Any],
    caller_role: str | None,
    assessment: Assessment,
) -> dict[str, Any]:
    fingerprint = action_fingerprint(command, params, caller_role)
    with _LOCK:
        state = _read_state()
        for record in state["pending"].values():
            if record.get("fingerprint") == fingerprint:
                return dict(record)
        approval_id = str(uuid.uuid4())
        record = {
            "id": approval_id,
            "fingerprint": fingerprint,
            "command": command,
            "callerRole": caller_role,
            "severity": assessment.severity.value,
            "categories": list(assessment.categories),
            "reason": assessment.reason,
            "paramsSummary": compact_params(params),
            "createdAt": _utc_now(),
            "status": "pending",
        }
        state["pending"][approval_id] = record
        _prune_oldest(state["pending"], _MAX_PENDING)
        _write_state(state)
        return dict(record)


def is_approved(fingerprint: str) -> bool:
    with _LOCK:
        return fingerprint in _read_state()["approved"]


def list_pending(limit: int = 100) -> list[dict[str, Any]]:
    with _LOCK:
        records = list(_read_state()["pending"].values())
    records.sort(key=lambda item: str(item.get("createdAt", "")), reverse=True)
    return [dict(item) for item in records[: max(1, min(limit, 500))]]


def approve_pending(approval_id: str) -> dict[str, Any] | None:
    with _LOCK:
        state = _read_state()
        record = state["pending"].pop(approval_id, None)
        if record is None:
            return None
        approved = dict(record)
        approved["status"] = "approved"
        approved["approvedAt"] = _utc_now()
        fingerprint = str(approved["fingerprint"])
        state["approved"][fingerprint] = approved
        _prune_oldest(state["approved"], _MAX_APPROVED)
        _write_state(state)
        return dict(approved)


def reject_pending(approval_id: str) -> dict[str, Any] | None:
    with _LOCK:
        state = _read_state()
        record = state["pending"].pop(approval_id, None)
        if record is None:
            return None
        rejected = dict(record)
        rejected["status"] = "rejected"
        rejected["rejectedAt"] = _utc_now()
        state["rejected"][approval_id] = rejected
        _write_state(state)
        return dict(rejected)
