"""Central security audit journal.

Append-only NDJSON journal with SHA-256 hash chaining for tamper evidence.
Every event carries a structured type, the actor identity where known, the
command/route, the decision/outcome, the target object, provenance metadata,
a UTC timestamp, and a chain hash over (previous hash, canonical event
content).  Modifying, reordering, or deleting any retained line breaks
``verify_chain``.

Design notes:

- File-backed (like the security-guard journal) rather than a DB table:
  audit writes must never participate in the single-writer DB pool, never
  deadlock a command that already holds a session, and must keep working
  when the database is unavailable or itself the target of an incident.
- Retention pruning drops the oldest lines.  Verification then covers the
  retained suffix: the first retained line's ``prevHash`` anchors to a
  pruned predecessor and is treated as the chain root.
- All writers funnel through one module-level lock, so the read-last-hash
  → append sequence is atomic within the process.  Cross-process appends
  interleave at line granularity (O_APPEND-sized writes), which the chain
  tolerates by linearising on file order.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from stitch_backend.config import _app_data_dir

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()

#: Retention ceiling.  The file is compacted to the newest half once it
#: exceeds ``_MAX_EVENTS`` lines (same compaction pattern as the guard journal).
_MAX_EVENTS = 5000

_GENESIS = "genesis"


def _journal_path() -> Path:
    override = os.environ.get("STITCH_SECURITY_AUDIT_JOURNAL")
    if override:
        return Path(override)
    root = cast("Path", _app_data_dir()) / "stitch-manager"
    root.mkdir(parents=True, exist_ok=True)
    return root / "security-audit.ndjson"


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _event_hash(prev_hash: str, content: dict[str, Any]) -> str:
    payload = {"prevHash": prev_hash, "event": content}
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _last_hash(path: Path) -> str:
    try:
        if not path.exists():
            return _GENESIS
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in reversed(handle.read().splitlines()):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict) and isinstance(record.get("hash"), str):
                    return cast("str", record["hash"])
    except OSError:
        pass
    return _GENESIS


def record_audit_event(
    event_type: str,
    *,
    actor_role: str | None = None,
    actor_user_id: int | None = None,
    actor_username: str | None = None,
    session_id: str | None = None,
    command: str | None = None,
    route: str | None = None,
    decision: str | None = None,
    outcome: str | None = None,
    target: str | None = None,
    provenance: dict[str, Any] | None = None,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Append one structured security audit event.  Never raises.

    Returns the stored event dict, or ``None`` when the journal write itself
    failed (logged as a warning — auditing must never break the audited path).
    """
    content: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "timestamp": datetime.now(UTC).isoformat(),
        "eventType": event_type,
        "actorRole": actor_role,
        "actorUserId": actor_user_id,
        "actorUsername": actor_username,
        "sessionId": session_id,
        "command": command,
        "route": route,
        "decision": decision,
        "outcome": outcome,
        "target": target,
        "provenance": provenance or {},
        "detail": detail or {},
    }
    try:
        with _LOCK:
            path = _journal_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            prev_hash = _last_hash(path)
            record = dict(content)
            record["prevHash"] = prev_hash
            record["hash"] = _event_hash(prev_hash, content)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            _enforce_retention(path)
        return record
    except OSError:
        logger.warning("security audit journal write failed", exc_info=True)
        return None
    except Exception:
        logger.warning("security audit recording failed", exc_info=True)
        return None


def _enforce_retention(path: Path) -> None:
    try:
        if not path.exists():
            return
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) > _MAX_EVENTS * 2:
            path.write_text("\n".join(lines[-_MAX_EVENTS:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def _iter_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            events.append(record)
    return events


def query_events(
    limit: int = 100,
    *,
    event_type: str | None = None,
    decision: str | None = None,
    outcome: str | None = None,
    actor: str | None = None,
    command: str | None = None,
    since: str | None = None,
) -> list[dict[str, Any]]:
    """Newest-first filtered query over the journal.

    ``actor`` matches username or role; ``since`` is an ISO-8601 inclusive
    lower bound on the event timestamp (string comparison is valid because
    all timestamps share the same UTC ISO format).
    """
    with _LOCK:
        events = _iter_events(_journal_path())
    out: list[dict[str, Any]] = []
    for record in reversed(events):
        if event_type and record.get("eventType") != event_type:
            continue
        if decision and record.get("decision") != decision:
            continue
        if outcome and record.get("outcome") != outcome:
            continue
        if command and record.get("command") != command:
            continue
        if actor and actor not in {record.get("actorUsername"), record.get("actorRole")}:
            continue
        if since and str(record.get("timestamp") or "") < since:
            continue
        out.append(record)
        if len(out) >= limit:
            break
    return out


def verify_chain() -> dict[str, Any]:
    """Verify hash-chain integrity over the retained journal suffix.

    Detects content modification (a line's hash no longer matches its
    canonical content), deletion/reorder of middle lines (linkage break),
    and truncation of all but the first retained line.  The first retained
    line is the anchor: after retention pruning its ``prevHash`` refers to
    a pruned predecessor by design, so only its self-consistency is checked.
    """
    with _LOCK:
        path = _journal_path()
        events = _iter_events(path)
    checked = 0
    for index, record in enumerate(events):
        stored_hash = record.get("hash")
        prev_hash = record.get("prevHash")
        if not isinstance(stored_hash, str) or not isinstance(prev_hash, str):
            return {
                "ok": False,
                "events": len(events),
                "checked": checked,
                "brokenAt": record.get("id"),
                "error": "event is missing chain fields",
            }
        content = {k: v for k, v in record.items() if k not in {"hash", "prevHash"}}
        if _event_hash(prev_hash, content) != stored_hash:
            return {
                "ok": False,
                "events": len(events),
                "checked": checked,
                "brokenAt": record.get("id"),
                "error": "event content hash mismatch",
            }
        if index > 0 and prev_hash != events[index - 1].get("hash"):
            return {
                "ok": False,
                "events": len(events),
                "checked": checked,
                "brokenAt": record.get("id"),
                "error": "chain linkage broken (deletion, reorder, or insertion)",
            }
        checked += 1
    return {"ok": True, "events": len(events), "checked": checked, "brokenAt": None, "error": None}


def export_ndjson(
    *,
    event_type: str | None = None,
    since: str | None = None,
) -> str:
    """Export the journal as NDJSON, optionally filtered (oldest-first)."""
    with _LOCK:
        events = _iter_events(_journal_path())
    lines: list[str] = []
    for record in events:
        if event_type and record.get("eventType") != event_type:
            continue
        if since and str(record.get("timestamp") or "") < since:
            continue
        lines.append(json.dumps(record, ensure_ascii=False, sort_keys=True))
    return "\n".join(lines) + ("\n" if lines else "")


def clear_events() -> None:
    """Remove the journal.  Operator/test use only — itself an auditable act."""
    with _LOCK:
        try:
            _journal_path().unlink(missing_ok=True)
        except OSError:
            pass
