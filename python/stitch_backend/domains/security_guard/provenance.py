"""Hash-only provenance ledger for untrusted upstream content.

The ledger never stores response text.  It stores rolling word-shingle hashes so
later control-plane commands can be correlated with text that originated from
an untrusted model/API response without creating a second secret/content log.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import deque
from typing import Any

_WORD_RE = re.compile(r"[\w-]+", re.UNICODE)
_SHINGLE_WORDS = 6
_MIN_WORDS = 4
_MAX_ENTRIES = 300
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
    def __init__(self) -> None:
        self._entries: deque[dict[str, Any]] = deque()
        self._lock = threading.Lock()

    def mark(self, text: str, *, source: str) -> int:
        hashes = shingles_for_text(text)
        if not hashes:
            return 0
        now = time.time()
        with self._lock:
            self._entries.append({
                "created": now,
                "source": source[:120],
                "hashes": hashes,
            })
            while len(self._entries) > _MAX_ENTRIES:
                self._entries.popleft()
            self._expire_locked(now)
        return len(hashes)

    def match(self, text: str) -> dict[str, Any] | None:
        hashes = shingles_for_text(text)
        if not hashes:
            return None
        now = time.time()
        best: dict[str, Any] | None = None
        with self._lock:
            self._expire_locked(now)
            for entry in reversed(self._entries):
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

    def _expire_locked(self, now: float) -> None:
        while self._entries and now - self._entries[0]["created"] > _MAX_AGE_SECONDS:
            self._entries.popleft()


untrusted_content_ledger = UntrustedContentLedger()


def reset_untrusted_content_ledger() -> None:
    untrusted_content_ledger.reset()


def _interesting_string(value: str) -> bool:
    return len(_words(value)) >= _MIN_WORDS


def _collect_strings(value: Any, out: list[str], depth: int = 0) -> None:
    if depth > 8 or len(out) >= 200:
        return
    if isinstance(value, str):
        if _interesting_string(value):
            out.append(value)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            # Structural fields such as ids/model names are not useful
            # provenance.  Content-bearing fields are followed recursively.
            if str(key) in {"content", "text", "output", "arguments", "input", "message"} or isinstance(item, (dict, list)):
                _collect_strings(item, out, depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_strings(item, out, depth + 1)


def _collect_sse_strings(body: str, out: list[str]) -> None:
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("data:") or line == "data: [DONE]":
            continue
        try:
            payload = json.loads(line[5:].strip())
        except json.JSONDecodeError:
            continue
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
        for fragment in fragments[:200]:
            marked += untrusted_content_ledger.mark(fragment, source=source)
        return marked
    except Exception:
        return 0
