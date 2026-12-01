"""Hash-only provenance ledger for untrusted upstream content.

The ledger never stores response text.  It stores rolling word-shingle hashes so
later control-plane commands can be correlated with text that originated from
an untrusted model/API response without creating a second secret/content log.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

_WORD_RE = re.compile(r"[\w-]+", re.UNICODE)
_SHINGLE_WORDS = 6
_MIN_WORDS = 4
_MAX_ENTRIES = 5000
_MAX_AGE_SECONDS = 12 * 60 * 60


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(text.casefold())


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def shingles_for_text(text: str) -> set[str]:
    words = _words(text)
    if len(words) < _MIN_WORDS:
        return set()
    if len(words) <= _SHINGLE_WORDS:
        return {_digest(" ".join(words))}
    return {
        _digest(" ".join(words[index:index + _SHINGLE_WORDS]))
        for index in range(0, len(words) - _SHINGLE_WORDS + 1)
    }


class UntrustedContentLedger:
    """Hash-only ledger shared across backend and MCP processes when SQLite is used.

    The in-memory deque is a fast path for same-process correlation. Entries are
    also persisted as hashes in the application SQLite database so provenance
    survives process boundaries (backend proxy process vs MCP server process).
    Persistence is best-effort: model traffic must never fail because the local
    ledger database is temporarily locked or unavailable.
    """

    def __init__(self) -> None:
        self._entries: deque[dict[str, Any]] = deque()
        self._lock = threading.Lock()
        self._db_ready = False
        self._db_disabled = False
        self._write_count = 0

    def mark(self, text: str, *, source: str) -> int:
        hashes = shingles_for_text(text)
        if not hashes:
            return 0
        now = time.time()
        source = source[:120]
        with self._lock:
            self._entries.append({
                "created": now,
                "source": source,
                "hashes": hashes,
            })
            while len(self._entries) > _MAX_ENTRIES:
                self._entries.popleft()
            self._expire_locked(now)
        self._persist_entry(now, source, hashes)
        return len(hashes)

    def match(self, text: str) -> dict[str, Any] | None:
        hashes = shingles_for_text(text)
        if not hashes:
            return None
        now = time.time()
        best: dict[str, Any] | None = None
        candidates: list[dict[str, Any]] = []
        with self._lock:
            self._expire_locked(now)
            candidates.extend(reversed(self._entries))
        candidates.extend(self._persistent_entries(now))
        for entry in candidates:
            overlap = len(hashes & entry["hashes"])
            if overlap == 0:
                continue
            # One shingle is enough when either side is a short complete
            # fragment; otherwise require two independent overlaps.
            required = 1 if min(len(hashes), len(entry["hashes"])) == 1 else 2
            if overlap < required:
                continue
            if best is None or overlap > best["overlap"]:
                best = {
                    "source": entry["source"],
                    "overlap": overlap,
                    "ageSeconds": max(0, int(now - entry["created"])),
                }
        return best

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()
        path = self._db_path()
        if path is None:
            return
        try:
            self._ensure_db(path)
            with sqlite3.connect(path, timeout=1.0) as conn:
                conn.execute("DELETE FROM security_provenance_entries")
        except Exception:
            pass

    def _expire_locked(self, now: float) -> None:
        while self._entries and now - self._entries[0]["created"] > _MAX_AGE_SECONDS:
            self._entries.popleft()

    def _db_path(self) -> Path | None:
        if self._db_disabled:
            return None
        try:
            from sqlalchemy.engine import make_url

            from stitch_backend.config import get_settings

            url = make_url(get_settings().database_url)
            if not url.drivername.startswith("sqlite") or not url.database or url.database == ":memory:":
                return None
            return Path(url.database)
        except Exception:
            return None

    def _ensure_db(self, path: Path) -> None:
        if self._db_ready:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path, timeout=1.0) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=1000")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS security_provenance_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created REAL NOT NULL,
                    source TEXT NOT NULL,
                    hashes TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_security_provenance_created "
                "ON security_provenance_entries(created)"
            )
        self._db_ready = True

    def _persist_entry(self, created: float, source: str, hashes: set[str]) -> None:
        path = self._db_path()
        if path is None:
            return
        try:
            self._ensure_db(path)
            with sqlite3.connect(path, timeout=1.0) as conn:
                conn.execute(
                    "INSERT INTO security_provenance_entries(created, source, hashes) VALUES (?, ?, ?)",
                    (created, source, json.dumps(sorted(hashes), separators=(",", ":"))),
                )
                self._write_count += 1
                if self._write_count % 100 == 0:
                    conn.execute(
                        "DELETE FROM security_provenance_entries WHERE created < ?",
                        (created - _MAX_AGE_SECONDS,),
                    )
                    conn.execute(
                        "DELETE FROM security_provenance_entries WHERE id NOT IN "
                        "(SELECT id FROM security_provenance_entries ORDER BY id DESC LIMIT ?)",
                        (_MAX_ENTRIES,),
                    )
        except Exception:
            # Provenance is a supporting signal, not a reason to fail model traffic.
            pass

    def _persistent_entries(self, now: float) -> list[dict[str, Any]]:
        path = self._db_path()
        if path is None or not path.exists():
            return []
        try:
            self._ensure_db(path)
            with sqlite3.connect(path, timeout=1.0) as conn:
                rows = conn.execute(
                    "SELECT created, source, hashes FROM security_provenance_entries "
                    "WHERE created >= ? ORDER BY id DESC LIMIT ?",
                    (now - _MAX_AGE_SECONDS, _MAX_ENTRIES),
                ).fetchall()
        except Exception:
            return []
        entries: list[dict[str, Any]] = []
        for created, source, encoded in rows:
            try:
                stored = set(json.loads(encoded))
            except (TypeError, ValueError):
                continue
            entries.append({"created": float(created), "source": str(source), "hashes": stored})
        return entries


untrusted_content_ledger = UntrustedContentLedger()


def reset_untrusted_content_ledger() -> None:
    untrusted_content_ledger.reset()


def _interesting_string(value: str) -> bool:
    return len(_words(value)) >= _MIN_WORDS


def _collect_strings(value: Any, out: list[str], depth: int = 0) -> None:
    if depth > 8 or len(out) >= 2000:
        return
    if isinstance(value, str):
        if _interesting_string(value):
            out.append(value)
        return
    if isinstance(value, dict):
        structural = {"id", "object", "model", "created", "type", "role", "status", "success", "code"}
        for key, item in value.items():
            # Structural scalar fields such as ids/model names are not useful
            # provenance.  Payloads otherwise use application-specific keys
            # (for example plugin echoes), so arbitrary scalar content is
            # followed while nested structures are always traversed.
            if isinstance(item, (dict, list)) or str(key) not in structural:
                _collect_strings(item, out, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_strings(item, out, depth + 1)


def _collect_sse_strings(body: str, out: list[str]) -> None:
    """Collect complete and reconstructed streaming text from an SSE capture.

    Token deltas are often one or two characters long.  Marking each frame
    independently therefore misses nearly every shingle; reconstruct the delta
    streams first, then retain complete content-bearing frames as fallback.
    """
    openai_streams: dict[int, list[str]] = {}
    anthropic_streams: dict[int, list[str]] = {}
    complete_payloads: list[Any] = []

    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("data:") or line == "data: [DONE]":
            continue
        try:
            payload = json.loads(line[5:].strip())
        except json.JSONDecodeError:
            continue
        complete_payloads.append(payload)

        choices = payload.get("choices") if isinstance(payload, dict) else None
        if isinstance(choices, list):
            for choice_index, choice in enumerate(choices):
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta") or choice.get("message") or {}
                if isinstance(delta, dict):
                    content = delta.get("content")
                    if isinstance(content, str):
                        openai_streams.setdefault(choice_index, []).append(content)

        if isinstance(payload, dict) and payload.get("type") == "content_block_delta":
            delta = payload.get("delta") or {}
            text = delta.get("text") if isinstance(delta, dict) else None
            if isinstance(text, str):
                index = payload.get("index")
                stream_index = index if isinstance(index, int) else 0
                anthropic_streams.setdefault(stream_index, []).append(text)

    for pieces in list(openai_streams.values()) + list(anthropic_streams.values()):
        reconstructed = "".join(pieces)
        if _interesting_string(reconstructed):
            out.append(reconstructed)

    for payload in complete_payloads:
        _collect_strings(payload, out)


def mark_upstream_payload(payload: Any, *, source: str = "upstream") -> int:
    """Mark text-bearing fragments of an upstream response as untrusted.

    Returns the number of stored shingle hashes.  This function is intentionally
    best-effort and never raises into model traffic.
    """
    try:
        fragments: list[str] = []
        if isinstance(payload, str) and "data:" in payload:
            _collect_sse_strings(payload, fragments)
        else:
            _collect_strings(payload, fragments)
        marked = 0
        for fragment in fragments[:2000]:
            marked += untrusted_content_ledger.mark(fragment, source=source)
        return marked
    except Exception:
        return 0
