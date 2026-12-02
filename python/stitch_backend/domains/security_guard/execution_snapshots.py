"""Content-addressed immutable snapshots for approved Python execution.

The approval digest proves which bytes were authorized.  This module closes the
remaining filesystem race by copying that exact measured closure into a
server-owned, content-addressed tree and exposing only the snapshot entrypoint
to the interpreter.  Existing snapshots are revalidated as exact trees before
reuse; a missing snapshot may be rebuilt from source bytes, while a present but
mismatched snapshot is treated as tampering and fails closed.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stitch_backend.config import _app_data_dir

from .approvals import (
    _artifact_digest_from_file_hashes,
    _python_dependency_closure,
)
from .artifact_binding import (
    ArtifactBindingError,
    approved_artifact_digests,
    expected_digest_for_key,
)


class ExecutionSnapshotError(ValueError):
    """Raised when an executable closure cannot be snapshotted safely."""


@dataclass(frozen=True)
class SnapshotFile:
    source_path: Path
    layout_path: Path
    relative_path: Path
    sha256: str


@dataclass(frozen=True)
class PythonClosureMeasurement:
    artifact_path: Path
    entry_path: Path
    files: tuple[SnapshotFile, ...]
    approval_digest: str
    snapshot_key: str

    def dependency_manifest(self) -> list[dict[str, str]]:
        """Scheduler-compatible absolute path + content hash manifest."""
        return [
            {"path": str(item.layout_path), "sha256": item.sha256}
            for item in self.files
        ]


@dataclass(frozen=True)
class PythonExecutionSnapshot:
    key: str
    root: Path
    entry_path: Path
    files: tuple[SnapshotFile, ...]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except (OSError, ValueError) as exc:
        raise ExecutionSnapshotError(f"cannot read executable artifact {path}: {exc}") from exc
    return digest.hexdigest()


def _layout_records(
    entries: list[tuple[Path, Path, str]],
) -> tuple[Path, tuple[SnapshotFile, ...]]:
    """Assign snapshot-relative paths while preserving source tree topology.

    ``entries`` are ``(copy source, layout identity, sha256)``.  The common
    parent becomes the snapshot root, so sibling/package relationships remain
    the same when the entrypoint is executed below that root.  Dependencies on
    another drive (or without a common path) cannot be represented faithfully
    and therefore fail closed.
    """
    if not entries:
        raise ExecutionSnapshotError("python dependency closure is empty")
    layout_paths = [layout for _source, layout, _sha in entries]
    if any(not path.is_absolute() for path in layout_paths):
        raise ExecutionSnapshotError("python dependency closure contains a non-absolute path")
    try:
        common = Path(os.path.commonpath([str(path.parent) for path in layout_paths]))
    except (OSError, ValueError) as exc:
        raise ExecutionSnapshotError(
            "python dependency closure cannot be represented in one snapshot tree"
        ) from exc

    records: list[SnapshotFile] = []
    seen: set[Path] = set()
    for source, layout, file_sha256 in entries:
        try:
            relative = layout.relative_to(common)
        except ValueError as exc:
            raise ExecutionSnapshotError(
                "python dependency escapes the snapshot layout root"
            ) from exc
        if (
            not relative.parts
            or any(part in {"", ".", ".."} for part in relative.parts)
            or relative.is_absolute()
        ):
            raise ExecutionSnapshotError("python dependency produced an unsafe snapshot path")
        # Windows filesystems are normally case-insensitive; normalize for the
        # collision check without changing the path used in the snapshot.
        collision_key = Path(os.path.normcase(str(relative)))
        if collision_key in seen:
            raise ExecutionSnapshotError("python dependency closure has colliding snapshot paths")
        seen.add(collision_key)
        records.append(
            SnapshotFile(
                source_path=source,
                layout_path=layout,
                relative_path=relative,
                sha256=file_sha256,
            )
        )
    return common, tuple(records)


def _snapshot_key(files: tuple[SnapshotFile, ...], layout_root: Path) -> str:
    payload = {
        "version": 1,
        # The same bytes in a different source tree are not necessarily the
        # same program: __file__-relative behavior and package topology are
        # location-sensitive.  Bind the machine-local layout root into the key
        # while still reusing snapshots for repeated executions of the same
        # approved artifact closure.
        "layoutRoot": os.path.normcase(str(layout_root)),
        "files": [
            {"path": item.relative_path.as_posix(), "sha256": item.sha256}
            for item in sorted(files, key=lambda entry: entry.relative_path.as_posix())
        ],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def measure_python_closure(script_path: str) -> PythonClosureMeasurement:
    """Measure the entrypoint and complete static local-import closure once.

    The returned approval digest is computed from these measured hashes rather
    than by re-reading mutable source files.  Copying later verifies every
    snapshot byte against the same hashes, so a swap during measurement/copy
    cannot result in unapproved bytes being canonized.
    """
    artifact_path = Path(script_path).expanduser()
    if not artifact_path.is_absolute():
        raise ExecutionSnapshotError("scriptPath must resolve to an absolute path")
    try:
        entry_path = artifact_path.resolve()
    except OSError as exc:
        raise ExecutionSnapshotError(f"cannot resolve scriptPath: {exc}") from exc
    if entry_path.suffix.lower() != ".py" or not entry_path.is_file():
        raise ExecutionSnapshotError("scriptPath must point to an existing .py file")

    dependency_files, closure_complete, closure_reason = _python_dependency_closure(entry_path)
    if not closure_complete:
        raise ExecutionSnapshotError(
            "python dependency closure could not be captured completely "
            f"({closure_reason or 'truncated'}); refusing to execute"
        )

    # ``_artifact_digest`` hashes the lexical artifact path first, followed by
    # resolved dependency paths in closure order.  Preserve that exact ordering
    # and those exact labels while reading each file only once for measurement.
    digest_entries: list[tuple[Path, str]] = [
        (artifact_path, _sha256_file(artifact_path))
    ]
    for dependency in dependency_files:
        digest_entries.append((dependency, _sha256_file(dependency)))
    approval_digest = _artifact_digest_from_file_hashes(artifact_path, digest_entries)

    layout_entries: list[tuple[Path, Path, str]] = [
        (artifact_path, entry_path, digest_entries[0][1])
    ]
    layout_entries.extend(
        (dependency, dependency, file_sha256)
        for dependency, file_sha256 in digest_entries[1:]
    )
    layout_root, files = _layout_records(layout_entries)
    return PythonClosureMeasurement(
        artifact_path=artifact_path,
        entry_path=entry_path,
        files=files,
        approval_digest=approval_digest,
        snapshot_key=_snapshot_key(files, layout_root),
    )


def _snapshot_base_dir() -> Path:
    return _app_data_dir() / "stitch-manager" / "execution-snapshots" / "python"


def _chmod_best_effort(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        # Windows exposes only a small subset of POSIX modes.  The read-only
        # bit is still useful there; failure must not make snapshot creation
        # impossible on filesystems without permission support.
        pass


def _prepare_base_dir() -> Path:
    base = _snapshot_base_dir()
    base.mkdir(parents=True, exist_ok=True)
    _chmod_best_effort(base.parent, 0o700)
    _chmod_best_effort(base, 0o700)
    return base


def _apply_readonly_tree(root: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames:
            _chmod_best_effort(Path(dirpath) / name, 0o444)
        for name in dirnames:
            _chmod_best_effort(Path(dirpath) / name, 0o555)
    _chmod_best_effort(root, 0o555)


def _make_writable_tree(root: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(root):
        for name in filenames:
            _chmod_best_effort(Path(dirpath) / name, 0o666)
        for name in dirnames:
            _chmod_best_effort(Path(dirpath) / name, 0o755)
    _chmod_best_effort(root, 0o755)


def _tree_is_exact_and_valid(root: Path, files: tuple[SnapshotFile, ...]) -> bool:
    if not root.is_dir() or root.is_symlink():
        return False
    expected = {
        Path(os.path.normcase(str(item.relative_path))): item for item in files
    }
    expected_dirs: set[Path] = set()
    for item in files:
        for parent in item.relative_path.parents:
            if parent.parts and str(parent) != ".":
                expected_dirs.add(Path(os.path.normcase(str(parent))))
    seen: set[Path] = set()
    seen_dirs: set[Path] = set()
    try:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            current = Path(dirpath)
            if current.is_symlink():
                return False
            for dirname in dirnames:
                directory = current / dirname
                if directory.is_symlink() or not directory.is_dir():
                    return False
                try:
                    dir_relative = directory.relative_to(root)
                except ValueError:
                    return False
                dir_key = Path(os.path.normcase(str(dir_relative)))
                if dir_key not in expected_dirs or dir_key in seen_dirs:
                    return False
                seen_dirs.add(dir_key)
            for filename in filenames:
                path = current / filename
                if path.is_symlink() or not path.is_file():
                    return False
                try:
                    relative = path.relative_to(root)
                except ValueError:
                    return False
                key = Path(os.path.normcase(str(relative)))
                if key not in expected or key in seen:
                    return False
                seen.add(key)
                try:
                    if _sha256_file(path) != expected[key].sha256:
                        return False
                except ExecutionSnapshotError:
                    return False
    except OSError:
        return False
    return seen == set(expected) and seen_dirs == expected_dirs


def _copy_verified(source: Path, destination: Path, expected_sha256: str) -> None:
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as src, destination.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
    except (OSError, ValueError) as exc:
        raise ExecutionSnapshotError(f"cannot copy executable artifact into snapshot: {exc}") from exc
    try:
        copied_sha256 = _sha256_file(destination)
    except ExecutionSnapshotError as exc:
        raise ExecutionSnapshotError(f"cannot verify copied executable snapshot: {exc}") from exc
    if copied_sha256 != expected_sha256:
        raise ExecutionSnapshotError(
            "source artifact mutated while copying into the immutable snapshot; refusing to execute"
        )


def _ensure_snapshot(
    files: tuple[SnapshotFile, ...], key: str
) -> PythonExecutionSnapshot:
    base = _prepare_base_dir()
    final = base / key
    if final.exists():
        if _tree_is_exact_and_valid(final, files):
            return PythonExecutionSnapshot(
                key=key,
                root=final,
                entry_path=final / files[0].relative_path,
                files=files,
            )
        raise ExecutionSnapshotError(
            "existing immutable execution snapshot failed content validation; refusing to execute"
        )

    staging = Path(tempfile.mkdtemp(prefix=f".{key[:16]}-", dir=base))
    try:
        for item in files:
            _copy_verified(
                item.source_path,
                staging / item.relative_path,
                item.sha256,
            )
        _apply_readonly_tree(staging)
        if not _tree_is_exact_and_valid(staging, files):
            raise ExecutionSnapshotError("immutable execution snapshot verification failed")
        try:
            os.rename(staging, final)
        except OSError:
            if final.exists() and _tree_is_exact_and_valid(final, files):
                return PythonExecutionSnapshot(
                    key=key,
                    root=final,
                    entry_path=final / files[0].relative_path,
                    files=files,
                )
            raise
        return PythonExecutionSnapshot(
            key=key,
            root=final,
            entry_path=final / files[0].relative_path,
            files=files,
        )
    except (OSError, ExecutionSnapshotError) as exc:
        if isinstance(exc, ExecutionSnapshotError):
            raise
        raise ExecutionSnapshotError(f"cannot finalize immutable execution snapshot: {exc}") from exc
    finally:
        if staging.exists():
            _make_writable_tree(staging)
            shutil.rmtree(staging, ignore_errors=True)


def ensure_python_execution_snapshot(
    measurement: PythonClosureMeasurement,
) -> PythonExecutionSnapshot:
    return _ensure_snapshot(measurement.files, measurement.snapshot_key)


def prepare_python_execution_snapshot(
    params: dict[str, Any],
    command: str,
    key: str,
    script_path: str,
) -> PythonExecutionSnapshot:
    """Verify approval binding and return the immutable entrypoint to execute."""
    measurement = measure_python_closure(script_path)
    digests = approved_artifact_digests(params, command)
    if digests is not None:
        expected = expected_digest_for_key(digests, key)
        if expected is None:
            raise ArtifactBindingError(f"approved artifact digest is missing for {key}")
        if measurement.approval_digest != expected:
            raise ArtifactBindingError(
                f"{key} content changed after security approval; refusing to execute"
            )
    return ensure_python_execution_snapshot(measurement)


def _layout_from_dependency_manifest(
    manifest: list[dict[str, str]],
) -> tuple[tuple[SnapshotFile, ...], str]:
    entries: list[tuple[Path, Path, str]] = []
    for item in manifest:
        raw_path = item.get("path")
        file_sha256 = item.get("sha256")
        if (
            not isinstance(raw_path, str)
            or not raw_path
            or not isinstance(file_sha256, str)
            or len(file_sha256) != 64
            or any(ch not in "0123456789abcdef" for ch in file_sha256.lower())
        ):
            raise ExecutionSnapshotError("pinned python dependency manifest is malformed")
        path = Path(raw_path).expanduser()
        if not path.is_absolute():
            raise ExecutionSnapshotError("pinned python dependency path is not absolute")
        entries.append((path, path, file_sha256.lower()))
    layout_root, files = _layout_records(entries)
    return files, _snapshot_key(files, layout_root)


def python_snapshot_root_from_dependency_manifest(
    manifest: list[dict[str, str]],
) -> Path:
    """Return the derived server-owned snapshot root without trusting the database."""
    _files, key = _layout_from_dependency_manifest(manifest)
    return _snapshot_base_dir() / key


def ensure_python_snapshot_from_dependency_manifest(
    manifest: list[dict[str, str]],
) -> PythonExecutionSnapshot:
    """Reconstruct/reuse the content-addressed snapshot for a pinned manifest.

    Scheduler rows store absolute source paths and hashes.  The same layout
    rules as measurement derive the content key, so a snapshot created at
    scheduling time is reused without trusting either the mutable source path
    or a caller-controlled snapshot path.  If it is absent, source bytes are
    copied and verified against the pinned hashes once; if present, the exact
    immutable tree itself is enough and the source files are never opened.
    """
    files, key = _layout_from_dependency_manifest(manifest)
    return _ensure_snapshot(files, key)
