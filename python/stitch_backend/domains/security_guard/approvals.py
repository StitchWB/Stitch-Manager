"""Deferred approval queue for high-risk guard decisions.

The queue deliberately stores only hashes and redacted parameter summaries.  An
approval authorizes one retry of the exact command + canonical parameter tuple
for the same caller identity; it never stores or re-exposes credential material.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from stitch_backend.config import _app_data_dir

from .policy import Assessment, compact_params, review_params

_MAX_PENDING = 200
_MAX_APPROVED = 500
_MAX_REJECTED = 500
_MAX_HISTORY = 500
APPROVAL_TTL_SECONDS = 15 * 60
REJECTION_TTL_SECONDS = 60 * 60
_LOCK = threading.RLock()


def _state_path() -> Path:
    path = _app_data_dir() / "stitch-manager"
    path.mkdir(parents=True, exist_ok=True)
    return path / "security-guard-approvals.json"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _canonical_params(params: dict[str, Any]) -> str:
    stripped = {key: value for key, value in params.items() if not str(key).startswith("_caller_")}
    try:
        return json.dumps(stripped, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    except Exception:
        return repr(sorted(stripped.items()))


def _artifact_digest(value: Any) -> str:
    """Hash a local artifact file/directory used as an approval subject.

    Binding approval to bytes prevents the classic TOCTOU bypass where a path
    is approved while benign and replaced before the approved retry executes.
    Missing or unreadable artifacts are represented explicitly so retrying
    after creation/repair cannot consume an approval granted for a different
    byte-binding state.  Files are streamed rather than size-capped: omitting
    bytes from the digest is worse than paying local disk I/O for a rare
    operator-approved action.
    """
    if not isinstance(value, str) or not value:
        return "unavailable"
    try:
        path = Path(value).expanduser()
        if not path.exists():
            return "missing"
        digest = hashlib.sha256()
        files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
        for file_path in files:
            try:
                rel = str(file_path.relative_to(path if path.is_dir() else path.parent))
                file_digest = hashlib.sha256()
                with file_path.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        file_digest.update(chunk)
            except (OSError, ValueError):
                return "unreadable"
            digest.update(rel.encode("utf-8", errors="replace"))
            digest.update(bytes([0]))
            digest.update(file_digest.digest())
        return digest.hexdigest()
    except (OSError, ValueError):
        return "unreadable"

def _canonical_artifact_value(key: str, value: Any, params: dict[str, Any]) -> Any:
    if not isinstance(value, str) or not value:
        return value
    if key in {"pythonBinary", "binaryPath", "executablePath"}:
        env = params.get("env")
        path_env = None
        if isinstance(env, dict):
            raw_path = env.get("PATH")
            path_env = str(raw_path) if raw_path is not None else ""
        return shutil.which(value, path=path_env or os.environ.get("PATH")) or value
    path = Path(value)
    if not path.is_absolute():
        try:
            from stitch_backend.config import REPO_ROOT

            return str(REPO_ROOT / path)
        except Exception:
            return value
    return value


def _artifact_digests(params: dict[str, Any]) -> dict[str, str]:
    keys = {
        "path", "pluginPath", "packagePath", "sourcePath", "archivePath", "artifactPath",
        "scriptPath", "script", "pythonBinary", "binaryPath", "executablePath", "filePath",
        "configPath", "inputFile", "csvPath",
    }
    result: dict[str, str] = {}

    def walk(value: Any, prefix: str = "", depth: int = 0) -> None:
        if depth > 5:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                key_s = str(key)
                label = f"{prefix}.{key_s}" if prefix else key_s
                if key_s in keys:
                    canonical = _canonical_artifact_value(key_s, item, params)
                    result[label] = _artifact_digest(canonical)
                if isinstance(item, (dict, list, tuple)):
                    walk(item, label, depth + 1)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value[:50]):
                if isinstance(item, (dict, list, tuple)):
                    walk(item, f"{prefix}[{index}]", depth + 1)

    walk(params)
    return result


def action_fingerprint(command: str, params: dict[str, Any], caller_role: str | None) -> str:
    material = json.dumps(
        {
            "command": command,
            "callerRole": caller_role or "guest",
            "callerUserId": params.get("_caller_user_id"),
            "params": _canonical_params(params),
            "artifactDigests": _artifact_digests(params),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


@contextmanager
def _interprocess_state_lock():
    """Best-effort cross-process lock for the JSON approval state.

    The backend and stdio MCP server are separate processes.  Threading locks
    cannot serialize their read-modify-write cycles; the small sidecar lock
    file can.  Locking is intentionally blocking but covers only milliseconds
    of local JSON I/O.
    """
    lock_path = _state_path().with_suffix(".lock")
    handle = lock_path.open("a+b")
    try:
        try:
            import msvcrt

            handle.seek(0)
            msvcrt_any = cast("Any", msvcrt)
            msvcrt_any.locking(handle.fileno(), msvcrt_any.LK_LOCK, 1)
        except ImportError:
            import fcntl

            fcntl_any = cast("Any", fcntl)
            fcntl_any.flock(handle.fileno(), fcntl_any.LOCK_EX)
        yield
    finally:
        try:
            try:
                import msvcrt

                handle.seek(0)
                msvcrt_any = cast("Any", msvcrt)
                msvcrt_any.locking(handle.fileno(), msvcrt_any.LK_UNLCK, 1)
            except ImportError:
                import fcntl

                fcntl_any = cast("Any", fcntl)
                fcntl_any.flock(handle.fileno(), fcntl_any.LOCK_UN)
        finally:
            handle.close()


def _empty_state() -> dict[str, dict[str, dict[str, Any]]]:
    return {"pending": {}, "approved": {}, "rejected": {}, "history": {}}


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
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
    tmp.replace(path)


def _prune_oldest(records: dict[str, dict[str, Any]], limit: int) -> None:
    if len(records) <= limit:
        return
    ordered = sorted(
        records,
        key=lambda key: str(
            records[key].get("createdAt")
            or records[key].get("approvedAt")
            or records[key].get("rejectedAt")
            or records[key].get("consumedAt")
            or ""
        ),
    )
    for key in ordered[: len(records) - limit]:
        records.pop(key, None)


def _expiry_iso(seconds: int) -> str:
    return _iso(_utc_now() + timedelta(seconds=seconds))


def _is_expired(record: dict[str, Any], field: str = "expiresAt") -> bool:
    expires = _parse_time(record.get(field))
    return expires is not None and expires <= _utc_now()


def _move_to_history(state: dict[str, dict[str, dict[str, Any]]], record: dict[str, Any], status: str) -> None:
    item = dict(record)
    item["status"] = status
    if status == "consumed":
        item["consumedAt"] = _iso(_utc_now())
    elif status == "expired":
        item["expiredAt"] = _iso(_utc_now())
    history_id = str(item.get("id") or uuid.uuid4())
    state["history"][history_id] = item
    _prune_oldest(state["history"], _MAX_HISTORY)


def queue_pending(
    command: str,
    params: dict[str, Any],
    caller_role: str | None,
    assessment: Assessment,
) -> dict[str, Any]:
    fingerprint = action_fingerprint(command, params, caller_role)
    now = _iso(_utc_now())
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        for record in state["pending"].values():
            if record.get("fingerprint") == fingerprint:
                record["attempts"] = int(record.get("attempts") or 1) + 1
                record["lastSeenAt"] = now
                _write_state(state)
                return dict(record)
        approval_id = str(uuid.uuid4())
        record = {
            "id": approval_id,
            "fingerprint": fingerprint,
            "command": command,
            "callerRole": caller_role,
            "callerUserId": params.get("_caller_user_id"),
            "callerUsername": params.get("_caller_username"),
            "severity": assessment.severity.value,
            "categories": list(assessment.categories),
            "reason": assessment.reason,
            "paramsSummary": compact_params(params),
            "paramsReview": review_params(params),
            "createdAt": now,
            "lastSeenAt": now,
            "attempts": 1,
            "status": "pending",
        }
        state["pending"][approval_id] = record
        _prune_oldest(state["pending"], _MAX_PENDING)
        _write_state(state)
        return dict(record)


def pending_rate_exceeded(caller_role: str | None, caller_user_id: Any, limit: int = 30) -> bool:
    """Return True when one caller identity is flooding the approval inbox."""
    cutoff = _utc_now() - timedelta(hours=1)
    with _LOCK, _interprocess_state_lock():
        records = list(_read_state()["pending"].values())
    count = 0
    for record in records:
        created = _parse_time(record.get("createdAt"))
        if created is None or created < cutoff:
            continue
        if record.get("callerRole") == caller_role and record.get("callerUserId") == caller_user_id:
            count += 1
    return count >= limit


def active_rejection(fingerprint: str) -> dict[str, Any] | None:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        changed = False
        for key, record in list(state["rejected"].items()):
            if _is_expired(record, "suppressUntil"):
                state["rejected"].pop(key, None)
                _move_to_history(state, record, "expired")
                changed = True
        if changed:
            _write_state(state)
        for record in state["rejected"].values():
            if record.get("fingerprint") == fingerprint:
                return dict(record)
    return None


def consume_approved(fingerprint: str) -> bool:
    """Consume a one-shot approval for *fingerprint* if present and unexpired."""
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        changed = False
        for key, record in list(state["approved"].items()):
            if _is_expired(record):
                state["approved"].pop(key, None)
                _move_to_history(state, record, "expired")
                changed = True
        approved_record = state["approved"].pop(fingerprint, {}) or None
        if approved_record is not None:
            _move_to_history(state, approved_record, "consumed")
            changed = True
        if changed:
            _write_state(state)
        return approved_record is not None


def is_approved(fingerprint: str) -> bool:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        record = state["approved"].get(fingerprint)
        return bool(record and not _is_expired(record))


def list_pending(limit: int = 100) -> list[dict[str, Any]]:
    with _LOCK, _interprocess_state_lock():
        records = list(_read_state()["pending"].values())
    records.sort(key=lambda item: str(item.get("createdAt", "")), reverse=True)
    return [dict(item) for item in records[: max(1, min(limit, 500))]]


def approve_pending(approval_id: str) -> dict[str, Any] | None:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        record = state["pending"].pop(approval_id, None)
        if record is None:
            return None
        approved = dict(record)
        approved["status"] = "approved"
        approved["approvalKind"] = "once"
        approved["approvedAt"] = _iso(_utc_now())
        approved["expiresAt"] = _expiry_iso(APPROVAL_TTL_SECONDS)
        fingerprint = str(approved["fingerprint"])
        state["approved"][fingerprint] = approved
        _prune_oldest(state["approved"], _MAX_APPROVED)
        _write_state(state)
        return dict(approved)


def reject_pending(approval_id: str) -> dict[str, Any] | None:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        record = state["pending"].pop(approval_id, None)
        if record is None:
            return None
        rejected = dict(record)
        rejected["status"] = "rejected"
        rejected["rejectedAt"] = _iso(_utc_now())
        rejected["suppressUntil"] = _expiry_iso(REJECTION_TTL_SECONDS)
        state["rejected"][approval_id] = rejected
        _prune_oldest(state["rejected"], _MAX_REJECTED)
        _write_state(state)
        return dict(rejected)


def continuation_status(continuation_id: str) -> dict[str, Any] | None:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        record = state["pending"].get(continuation_id)
        if record is not None:
            return {"status": "pending", "approvalId": continuation_id, "command": record.get("command")}
        for record in state["approved"].values():
            if record.get("id") == continuation_id:
                if _is_expired(record):
                    return {"status": "expired", "approvalId": continuation_id, "command": record.get("command")}
                return {"status": "approved", "approvalId": continuation_id, "command": record.get("command"), "retryCommand": True}
        for record in state["rejected"].values():
            if record.get("id") == continuation_id:
                return {"status": "rejected", "approvalId": continuation_id, "command": record.get("command")}
        record = state["history"].get(continuation_id)
        if record is not None:
            return {"status": record.get("status", "resolved"), "approvalId": continuation_id, "command": record.get("command")}
    return None
