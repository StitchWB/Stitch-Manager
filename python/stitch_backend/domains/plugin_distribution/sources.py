"""Plugin source abstraction — git repo + release asset fetch (todo 26).

Two trust tiers mirroring the existing channels (plan §addendum):
  - repo@ref (dev tier): clone url@ref, pin commit SHA into ``.source.json``.
    Unsigned → gated like plugins-local (``STITCH_DEV_MODE`` OR admin trust).
    Installs to ``plugins-local/{id}/`` (same as ``dev_install``).
  - release asset (distribution tier): download tarball, verify sha256 BEFORE
    extract.  Signed → ``install_package`` (signature verify path).  Unsigned
    → community tier gating (``STITCH_COMMUNITY_SERVICES`` for kind=service,
    ``STITCH_COMMUNITY_ENABLED`` for kind=data), installs to
    ``community/{id}/{version}/``.

The fetch + install pipeline reuses the same patterns as
``community_commands.py`` (unsigned community install) and ``sync.py``
(signed ``install_package``) — no new install logic, only the source
materialization (git clone / tarball download) is new.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import httpx

from autoreg.plugin.crypto import load_embedded_pubkey, package_is_signed, read_manifest
from autoreg.plugin.install import install_package
from autoreg.plugin.layout import plugins_local_dir
from autoreg.plugin.loader import _community_enabled, _community_services_enabled

from .community import _atomic_replace_dir, _package_dir

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

_SOURCE_SIDECAR = ".source.json"
_GIT_TIMEOUT = 60
_HTTP_TIMEOUT = 60.0
_MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
_MAX_ARCHIVE_MEMBERS = 2000
_MAX_ARCHIVE_TOTAL_BYTES = 256 * 1024 * 1024
_MAX_ARCHIVE_MEMBER_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class PluginSourceSpec:
    """Describes a plugin source to fetch + install.

    type: ``'git'`` for repo@ref clone, ``'release'`` for tarball download.
    url: git URL (git mode) or tarball URL (release mode).  Local file
        paths are accepted for release assets (tests / local dev).
    ref: branch/tag/SHA to checkout (git mode).  Defaults to ``'main'``.
    release: tag name (release mode, informational).
    expected_sha256: required for release mode (checksum verify before
        extract).  Optional for git (commit SHA is pinned post-clone).
    expected_commit_sha: optional git commit SHA that the cloned HEAD must
        match exactly.  Used when an approval flow resolved a mutable ref and
        execution must remain bound to that approved commit.
    auth_token: optional Bearer token sent on the release download.  Callers
        must only set it for first-party URLs (e.g. the distribution
        server's ``/community-pkg/``) — it is attached verbatim.
    """

    type: str
    url: str | None = None
    ref: str | None = None
    release: str | None = None
    expected_sha256: str | None = None
    auth_token: str | None = None
    # Appended after the existing fields so positional construction by older
    # callers keeps the pre-change argument meanings.
    expected_commit_sha: str | None = None


class SourceError(Exception):
    """Raised when a source fetch or trust-gate check is refused."""

    def __init__(self, reason: str, message: str) -> None:
        self.reason = reason
        super().__init__(message)


# ── fetch ────────────────────────────────────────────────────────────────────


async def fetch(spec: PluginSourceSpec, dest_dir: Path) -> Path:
    """Materialize a plugin package dir from ``spec`` into ``dest_dir``.

    Returns the package directory (containing ``plugin.json``).
    Raises :class:`SourceError` on any failure.
    """
    if spec.type == "git":
        return _fetch_git(spec, dest_dir)
    if spec.type == "release":
        return await _fetch_release(spec, dest_dir)
    raise SourceError("bad_type", f"unsupported source type: {spec.type}")


# ── git mode ─────────────────────────────────────────────────────────────────


def _fetch_git(spec: PluginSourceSpec, dest_dir: Path) -> Path:
    """Clone url@ref into dest_dir, pin commit SHA, write .source.json."""
    if not spec.url:
        raise SourceError("no_url", "git source requires url")
    ref = spec.ref or "main"

    tmp_clone = Path(tempfile.mkdtemp(prefix="stitch-src-git-"))
    try:
        _git_clone(spec.url, ref, tmp_clone)
        commit_sha = _git_rev_parse(tmp_clone)
        if spec.expected_commit_sha is not None:
            expected_commit = spec.expected_commit_sha.lower()
            if not _looks_like_sha(expected_commit):
                raise SourceError(
                    "bad_expected_commit",
                    "git expected_commit_sha must be a 40-character hex commit SHA",
                )
            if commit_sha.lower() != expected_commit:
                raise SourceError(
                    "commit_mismatch",
                    "git commit mismatch after clone: "
                    f"expected {expected_commit}, got {commit_sha.lower()}",
                )

        pkg_dir = _find_package_dir(tmp_clone)
        if pkg_dir is None:
            raise SourceError(
                "no_manifest", f"no plugin.json found in git clone of {spec.url}"
            )

        dest_dir.mkdir(parents=True, exist_ok=True)
        _copy_package(pkg_dir, dest_dir)
        _write_source_sidecar(
            dest_dir,
            {
                "url": spec.url,
                "ref": ref,
                "commit_sha": commit_sha,
                "fetched_at": _now_iso(),
            },
        )
        return dest_dir
    finally:
        shutil.rmtree(tmp_clone, ignore_errors=True)


def _validate_git_url(url: str) -> None:
    """Reject remote-helper transports and unsafe URL schemes.

    ``ext::`` URLs can execute a transport command when enabled in local Git
    configuration, so plugin source URLs are restricted to ordinary network
    schemes, SCP-style SSH, or local filesystem paths used by development
    fixtures.
    """
    from urllib.parse import urlsplit

    stripped = url.strip()
    if stripped != url or not stripped or any(ch.isspace() for ch in stripped):
        raise SourceError("bad_url", f"unsafe git url: {url!r}")
    if "::" in stripped:
        raise SourceError("bad_url", f"remote-helper git urls are forbidden: {url!r}")
    scheme = urlsplit(stripped).scheme.lower()
    if scheme and scheme not in {"https", "ssh", "file"}:
        raise SourceError("bad_url", f"unsupported git url scheme: {scheme!r}")


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_PROTOCOL_FROM_USER"] = "0"
    env["GIT_ALLOW_PROTOCOL"] = "https:ssh:file"
    return env


def _git_clone(url: str, ref: str, dest: Path) -> None:
    """Clone url@ref into dest (depth 1 for branches/tags, full for SHA).

    SECURITY: url and ref are validated against leading dashes and every
    positional argument is placed after a ``--`` separator so attacker-
    controlled values can never be parsed as git options (argument
    injection, e.g. ``--upload-pack=...``).
    """
    _validate_git_url(url)
    if url.startswith("-"):
        raise SourceError(
            "bad_url", f"git url must not start with '-': {url!r}"
        )
    if ref.startswith("-"):
        raise SourceError(
            "bad_ref", f"git ref must not start with '-': {ref!r}"
        )
    if _looks_like_sha(ref):
        # Shallow clone by SHA is unreliable across git versions / hosts.
        result = subprocess.run(
            ["git", "clone", "--quiet", "--", url, str(dest)],
            capture_output=True, text=True, timeout=_GIT_TIMEOUT, env=_git_env(),
        )
        if result.returncode != 0:
            raise SourceError(
                "clone_failed",
                f"git clone failed: {result.stderr.strip() or result.stdout.strip()}",
            )
        result = subprocess.run(
            ["git", "-C", str(dest), "checkout", "--quiet", "--", ref],
            capture_output=True, text=True, timeout=_GIT_TIMEOUT, env=_git_env(),
        )
        if result.returncode != 0:
            raise SourceError(
                "checkout_failed",
                f"git checkout {ref} failed: {result.stderr.strip() or result.stdout.strip()}",
            )
    else:
        result = subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", ref, "--quiet", "--", url, str(dest)],
            capture_output=True, text=True, timeout=_GIT_TIMEOUT, env=_git_env(),
        )
        if result.returncode != 0:
            raise SourceError(
                "clone_failed",
                f"git clone --branch {ref} failed: {result.stderr.strip() or result.stdout.strip()}",
            )


def _git_rev_parse(repo: Path) -> str:
    """Return the pinned commit SHA of the cloned repo HEAD."""
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, timeout=10,
    )
    if result.returncode != 0:
        raise SourceError(
            "rev_parse_failed",
            f"git rev-parse HEAD failed: {result.stderr.strip()}",
        )
    return result.stdout.strip()


def _looks_like_sha(ref: str) -> bool:
    """True if ref looks like a 40-char hex git commit SHA."""
    return len(ref) == 40 and all(c in "0123456789abcdef" for c in ref.lower())


# ── release mode ─────────────────────────────────────────────────────────────


async def _fetch_release(spec: PluginSourceSpec, dest_dir: Path) -> Path:
    """Download tarball, verify sha256 BEFORE extract, locate package dir.

    Fails closed: a release source without ``expected_sha256`` is refused
    outright — an unverified mutable artifact must never be extracted or
    installed (the checksum is what binds the install to the bytes the
    user approved).
    """
    if not spec.url:
        raise SourceError("no_url", "release source requires url")
    if not spec.expected_sha256:
        raise SourceError(
            "no_checksum", "release source requires expected_sha256 (fail closed)"
        )

    data = await _download_or_read(spec.url, auth_token=spec.auth_token)

    actual_sha = hashlib.sha256(data).hexdigest()
    if actual_sha != spec.expected_sha256:
        raise SourceError(
            "checksum_mismatch",
            f"sha256 mismatch: expected {spec.expected_sha256}, got {actual_sha}",
        )

    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
        members = tf.getmembers()
        if len(members) > _MAX_ARCHIVE_MEMBERS:
            raise SourceError("archive_too_large", "release archive has too many members")
        total_size = 0
        for member in members:
            if member.size > _MAX_ARCHIVE_MEMBER_BYTES:
                raise SourceError("archive_too_large", f"release archive member too large: {member.name}")
            total_size += member.size
            if total_size > _MAX_ARCHIVE_TOTAL_BYTES:
                raise SourceError("archive_too_large", "release archive uncompressed size limit exceeded")
        # SECURITY: PEP 706 ``data`` filter — refuses entries that escape
        # dest_dir (``../`` traversal, absolute paths) and strips dangerous
        # mode bits.  A crafted tarball must NOT be able to write outside
        # the install dir.  Never drop this filter.
        tf.extractall(dest_dir, filter="data")

    pkg_dir = _find_package_dir(dest_dir)
    if pkg_dir is None:
        raise SourceError(
            "no_manifest", f"no plugin.json found in release tarball from {spec.url}"
        )
    return pkg_dir


def _local_sources_allowed() -> bool:
    """Local file sources are a dev/test affordance, off by default (SSRF/
    local-file-read hardening).  Set STITCH_ALLOW_LOCAL_SOURCES=1 to enable."""
    return os.environ.get("STITCH_ALLOW_LOCAL_SOURCES", "").strip() in ("1", "true")


async def _download_or_read(url: str, auth_token: str | None = None) -> bytes:
    """Download from an HTTP(S) URL; local file paths only in dev/test.

    ``file://`` / bare local paths are refused unless
    ``STITCH_ALLOW_LOCAL_SOURCES`` is set, so a poisoned catalog entry cannot
    read arbitrary local files in production.

    ``auth_token`` is sent as ``Authorization: Bearer`` when set (the
    distribution server's ``/community-pkg/`` downloads require it, OC5).
    """
    is_local = url.startswith("file://") or (
        not url.startswith(("http://", "https://"))
        and Path(url).exists()
        and Path(url).is_file()
    )
    if is_local:
        if not _local_sources_allowed():
            raise ValueError(f"local source URLs are disabled: {url}")
        local_path = Path(url[7:] if url.startswith("file://") else url)
        if local_path.stat().st_size > _MAX_DOWNLOAD_BYTES:
            raise ValueError("local source archive exceeds download size limit")
        return local_path.read_bytes()
    headers = {"Authorization": f"Bearer {auth_token}"} if auth_token else None
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        async with client.stream("GET", url, headers=headers) as resp:
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as exc:
                logger.error(
                    "HTTP %d downloading plugin from %s",
                    exc.response.status_code,
                    url,
                )
                raise SourceError(
                    "download_failed",
                    f"server denied download ({exc.response.status_code})",
                ) from exc
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes(1024 * 1024):
                total += len(chunk)
                if total > _MAX_DOWNLOAD_BYTES:
                    raise ValueError("plugin archive exceeds download size limit")
                chunks.append(chunk)
            return b"".join(chunks)


# ── shared helpers ───────────────────────────────────────────────────────────


def _find_package_dir(root: Path, max_depth: int = 2) -> Path | None:
    """Find a dir containing ``plugin.json``, searching up to max_depth."""
    if (root / "plugin.json").is_file():
        return root
    if max_depth <= 0:
        return None
    for entry in sorted(root.iterdir()):
        if entry.is_dir():
            found = _find_package_dir(entry, max_depth - 1)
            if found is not None:
                return found
    return None


def _copy_package(src: Path, dst: Path) -> None:
    """Copy package tree from src to dst (atomic-ish overwrite).

    The tree is staged under a sibling temp name and swapped into place,
    so a mid-copy failure never leaves ``dst`` half-written or deleted —
    callers installing over a prior trusted copy keep it intact on error.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    staging = dst.parent / f".{dst.name}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    try:
        shutil.copytree(src, staging)
        _atomic_replace_dir(staging, dst)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise


def _write_source_sidecar(pkg_dir: Path, data: dict[str, Any]) -> None:
    """Write ``.source.json`` sidecar into pkg_dir."""
    (pkg_dir / _SOURCE_SIDECAR).write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


# ── install hand-off ─────────────────────────────────────────────────────────


async def install_from_source(
    spec: PluginSourceSpec,
    *,
    trust: bool = False,
    force: bool = False,
    pin_gate: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """Fetch + install a plugin from spec, respecting trust tiers.

    ``pin_gate`` is an optional callable ``(pinned_sha: str) -> str | None``
    invoked for git sources AFTER the clone resolves the commit SHA but
    BEFORE anything is written into ``plugins-local/``.  When it returns a
    non-None error message the install is refused (``reason=pin_mismatch``)
    and any prior install is left byte-for-byte untouched — a TOFU pin
    mismatch can never overwrite the trusted copy.  Because git refs are
    mutable, the pinned commit SHA (not the ref) is what identifies the
    installed bytes; it is resolved at clone time via ``git rev-parse``
    and recorded in the ``.source.json`` sidecar.

    Returns ``{success, plugin_id, version, pinned_sha?}`` on success,
    or ``{success: False, error, reason?}`` on failure.
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="stitch-src-install-"))
    try:
        if spec.type == "git":
            # Trust policy is evaluated before any network/transport helper can run.
            _gate_dev(trust)
        pkg_dir = await fetch(spec, tmp_dir)
        manifest = read_manifest(pkg_dir)

        if spec.type == "git":
            pinned = _read_sidecar_sha(pkg_dir)
            if not pinned:
                # Fail closed: a git install without a resolved commit SHA
                # can never satisfy the pin-first contract.
                return {
                    "success": False,
                    "error": "git fetch produced no pinned commit SHA",
                    "reason": "no_pinned_sha",
                }
            if spec.expected_commit_sha is not None and pinned.lower() != spec.expected_commit_sha.lower():
                # ``_fetch_git`` performs this check immediately after clone;
                # repeat it at the install trust boundary so a custom/mocked
                # fetch path cannot widen the approved artifact binding.
                return {
                    "success": False,
                    "error": (
                        "git commit mismatch after clone: "
                        f"expected {spec.expected_commit_sha.lower()}, got {pinned.lower()}"
                    ),
                    "reason": "commit_mismatch",
                }
            if pin_gate is not None:
                gate_error = pin_gate(pinned)
                if gate_error:
                    return {
                        "success": False,
                        "error": gate_error,
                        "reason": "pin_mismatch",
                    }
                _install_to_local(pkg_dir, manifest)
            else:
                # Direct git installs use the same TOFU store as catalog
                # source-index installs.  Without this default, the admin
                # source command silently accepted every force-pushed ref.
                from .pins import PinMismatchError, pin_reservation

                try:
                    with pin_reservation(
                        manifest.id,
                        new_sha=pinned,
                        url=spec.url or "",
                        force=force,
                    ) as commit_pin:
                        _install_to_local(pkg_dir, manifest)
                        commit_pin()
                except PinMismatchError as exc:
                    return {
                        "success": False,
                        "error": str(exc),
                        "reason": "pin_mismatch",
                    }
            return {
                "success": True,
                "plugin_id": manifest.id,
                "version": manifest.version,
                "pinned_sha": pinned,
            }

        # Release mode: signed → install_package, unsigned → community tier.
        if package_is_signed(pkg_dir):
            pubkey = load_embedded_pubkey()
            if not pubkey:
                raise SourceError("no_pubkey", "no embedded public key for signature verify")
            install_package(pkg_dir, public_key_b64=pubkey)
            return {
                "success": True,
                "plugin_id": manifest.id,
                "version": manifest.version,
                "pinned_sha": None,
            }

        _gate_community(manifest.kind)
        _install_to_community(pkg_dir, manifest.id, manifest.version)
        return {
            "success": True,
            "plugin_id": manifest.id,
            "version": manifest.version,
            "pinned_sha": None,
        }
    except SourceError as exc:
        return {"success": False, "error": str(exc), "reason": exc.reason}
    except Exception as exc:  # noqa: BLE001 — surface as command error
        logger.warning("install_from_source failed: %s", exc)
        return {"success": False, "error": str(exc)}


def _gate_dev(trust: bool) -> None:
    """Dev-tier gate: allow when STITCH_DEV_MODE OR admin trust=True."""
    if trust:
        return
    raw = os.environ.get("STITCH_DEV_MODE", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return
    raise SourceError(
        "dev_gate", "git source requires STITCH_DEV_MODE or admin trust=True",
    )


def _gate_community(kind: str) -> None:
    """Community-tier gate for unsigned releases."""
    if kind == "service":
        if not _community_services_enabled():
            raise SourceError(
                "community_services_gate",
                "unsigned service release requires STITCH_COMMUNITY_SERVICES=1",
            )
    else:
        if not _community_enabled():
            raise SourceError(
                "community_gate",
                "unsigned release requires STITCH_COMMUNITY_ENABLED",
            )


def _install_to_local(pkg_dir: Path, manifest: Any) -> None:
    """Install to plugins-local/{id}/ (dev tier, like dev_install).

    Atomic-ish: the package is copied into a staging dir and vendored
    THERE, then swapped into place with :func:`_atomic_replace_dir` (which
    restores the previous install when the swap itself fails).  The prior
    trusted install is NEVER deleted before the new package is fully
    staged — a mid-copy or vendoring failure leaves it byte-for-byte
    intact.  Import direction note: ``stitch_plugin_tools`` never imports
    ``stitch_backend`` (zone-1), so this backend → tools import is
    acyclic; the lazy import mirrors ``dev_install``.
    """
    dest = plugins_local_dir() / manifest.id
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = dest.parent / f".{manifest.id}.tmp.{os.getpid()}.{uuid.uuid4().hex}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    try:
        shutil.copytree(pkg_dir, staging)

        module = manifest.entry.get("module") if manifest.entry else None
        if module and (staging / module).is_dir():
            from stitch_plugin_tools.vendoring import vendor_all
            vendor_all(staging / module)

        _atomic_replace_dir(staging, dest)
    except Exception:
        # Staging never swapped in — clean it up; dest is untouched.
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise


def _install_to_community(pkg_dir: Path, plugin_id: str, version: str) -> None:
    """Install to community/{id}/{version}/ (community tier, like install_community)."""
    target = _package_dir(plugin_id, version)
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / f".{version}.tmp.{os.getpid()}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(pkg_dir, staging)
    _atomic_replace_dir(staging, target)


def _read_sidecar_sha(pkg_dir: Path) -> str | None:
    """Read commit_sha from .source.json sidecar (git mode)."""
    sidecar = pkg_dir / _SOURCE_SIDECAR
    if not sidecar.is_file():
        return None
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
        return cast("str | None", data.get("commit_sha"))
    except (OSError, ValueError):
        return None
