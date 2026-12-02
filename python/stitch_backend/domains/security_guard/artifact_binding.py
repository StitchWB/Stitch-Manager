"""Execution-time verification for digest-bound security approvals.

The approval queue consumes a one-shot approval before the command handler runs.
These helpers carry the digest manifest measured at that consumption point into
the handler and re-check it immediately before the handler pins, copies, or
executes the artifact.  The binding is transport-internal: callers cannot use it
to widen an approval because the guard strips and replaces it on every command.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from .approvals import _artifact_digest, _canonical_artifact_value

GUARD_ARTIFACT_BINDING_KEY = "_guard_artifact_binding"
_INDEX_SUFFIX_RE = re.compile(r"\[\d+\]$")


class ArtifactBindingError(ValueError):
    """Raised when executable bytes no longer match the approved digest."""


def strip_artifact_binding(params: dict[str, Any]) -> None:
    """Remove caller-supplied execution binding metadata in place."""
    params.pop(GUARD_ARTIFACT_BINDING_KEY, None)


def attach_artifact_binding(
    params: dict[str, Any],
    *,
    command: str,
    fingerprint: str,
    artifact_digests: dict[str, str],
) -> None:
    """Attach the just-consumed approval manifest to this invocation."""
    params[GUARD_ARTIFACT_BINDING_KEY] = {
        "version": 1,
        "command": command,
        "fingerprint": fingerprint,
        "artifactDigests": dict(artifact_digests),
    }


def approved_artifact_digests(params: dict[str, Any], command: str) -> dict[str, str] | None:
    """Return the approved digest manifest, or None when this is not an approved retry.

    A present but malformed/mismatched binding is fail-closed.  Normally only the
    guard can produce this object because it strips caller input before policy
    evaluation; treating malformed data as an error protects direct/internal
    handler use as well.
    """
    raw = params.get(GUARD_ARTIFACT_BINDING_KEY)
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get("command") != command:
        raise ArtifactBindingError("invalid security approval artifact binding")
    digests = raw.get("artifactDigests")
    if not isinstance(digests, dict):
        raise ArtifactBindingError("security approval artifact binding has no digest manifest")
    result: dict[str, str] = {}
    for key, value in digests.items():
        if not isinstance(key, str) or not isinstance(value, str) or not value:
            raise ArtifactBindingError("security approval artifact digest manifest is malformed")
        result[key] = value
    return result


def _leaf_key(label: str) -> str:
    leaf = label.rsplit(".", 1)[-1]
    return _INDEX_SUFFIX_RE.sub("", leaf)


def expected_digest_for_key(digests: dict[str, str], key: str) -> str | None:
    """Find the unique digest entry for an artifact parameter key."""
    if key in digests:
        return digests[key]
    matches = [value for label, value in digests.items() if _leaf_key(label) == key]
    if len(matches) > 1:
        raise ArtifactBindingError(f"ambiguous approved artifact digest for {key}")
    return matches[0] if matches else None


def verify_approved_artifact(
    params: dict[str, Any],
    command: str,
    key: str,
    value: Any,
) -> bool:
    """Re-verify one artifact against the consumed approval manifest.

    Returns False when there is no approval binding (ordinary monitor/off-mode
    execution or direct legacy use).  Returns True after a successful check and
    raises :class:`ArtifactBindingError` when a bound artifact is missing from
    the manifest or its current bytes/dependency closure differ.
    """
    digests = approved_artifact_digests(params, command)
    if digests is None:
        return False
    expected = expected_digest_for_key(digests, key)
    if expected is None:
        raise ArtifactBindingError(f"approved artifact digest is missing for {key}")
    canonical = _canonical_artifact_value(key, value, params)
    actual = _artifact_digest(canonical)
    if actual != expected:
        raise ArtifactBindingError(
            f"{key} content changed after security approval; refusing to execute"
        )
    return True


def verify_approved_python_dependency_manifest(
    params: dict[str, Any],
    command: str,
    key: str,
    script_path: str,
    manifest: list[dict[str, str]] | None,
) -> bool:
    """Verify an already measured scheduler dependency manifest.

    Unlike :func:`verify_approved_artifact`, this does not re-read the mutable
    source files.  Scheduler creation must compare the exact bytes it just
    pinned; otherwise a swap-back between pinning and verification could store
    a malicious manifest while the second read sees the approved bytes again.
    """
    digests = approved_artifact_digests(params, command)
    if digests is None:
        return False
    expected = expected_digest_for_key(digests, key)
    if expected is None:
        raise ArtifactBindingError(f"approved artifact digest is missing for {key}")
    if not manifest:
        raise ArtifactBindingError(
            f"{key} dependency closure could not be pinned completely; refusing to execute"
        )

    entry_path = Path(script_path).expanduser()
    if not entry_path.is_absolute():
        try:
            from stitch_backend.config import REPO_ROOT

            entry_path = REPO_ROOT / entry_path
        except Exception:
            entry_path = entry_path.absolute()
    try:
        entry_path = entry_path.resolve()
    except OSError:
        pass

    aggregate = hashlib.sha256()
    seen: set[str] = set()
    for item in manifest:
        raw_path = item.get("path")
        file_sha = item.get("sha256")
        if (
            not isinstance(raw_path, str)
            or not raw_path
            or not isinstance(file_sha, str)
            or len(file_sha) != 64
            or any(ch not in "0123456789abcdef" for ch in file_sha.lower())
        ):
            raise ArtifactBindingError("pinned python dependency manifest is malformed")
        if raw_path in seen:
            continue
        seen.add(raw_path)
        file_path = Path(raw_path)
        try:
            rel = str(file_path.relative_to(entry_path.parent))
        except ValueError:
            rel = str(file_path)
        aggregate.update(rel.encode("utf-8", errors="replace"))
        aggregate.update(bytes([0]))
        aggregate.update(bytes.fromhex(file_sha))

    if aggregate.hexdigest() != expected:
        raise ArtifactBindingError(
            f"{key} pinned content differs from security approval; refusing to execute"
        )
    return True
