"""Community plugin channel — catalog client + install/uninstall (plan §3.5).

Community plugins are unsigned (trust=community) packages contributed via
GitHub PR to ``StitchWB/stitch-plugin-catalog``.  Catalog is a JSON index
at the repo root; packages live under ``plugins/<id>/<version>/`` and are
downloaded as a whole-repo zip from codeload.github.com.

This module NEVER raises — catalog failures degrade to an empty plugin
list with a warning, install failures return ``{"success": False, "error"}``.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx

from autoreg.plugin.install import safe_extract_zip
from autoreg.plugin.manifest import _PLUGIN_ID_RE, semver_sort_key, validate_manifest
from stitch_backend.core.shared_http import shared_ssl_context

from .activation import ActivationService
from .config import data_dir, server_url

logger = logging.getLogger(__name__)

_DEFAULT_CATALOG_URL = (
    "https://raw.githubusercontent.com/StitchWB/stitch-plugin-catalog/main/catalog.json"
)
_REPO_ZIP_URL = (
    "https://codeload.github.com/StitchWB/stitch-plugin-catalog/zip/refs/heads/main"
)
_CACHE_TTL_SECONDS = 60.0
_MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024

_catalog_cache: dict[str, Any] | None = None
_catalog_cache_ts: float = 0.0


def _catalog_url() -> str:
    return os.environ.get("STITCH_COMMUNITY_CATALOG_URL", _DEFAULT_CATALOG_URL)


def _community_root() -> Path:
    return data_dir() / "community"


_VERSION_RE = re.compile(
    r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?(?:\+[A-Za-z0-9.-]+)?$"
)


def _valid_catalog_identity(plugin_id: str, version: str) -> bool:
    """Catalog id/version become filesystem paths; keep them strictly safe."""
    return bool(_PLUGIN_ID_RE.fullmatch(plugin_id)) and bool(_VERSION_RE.fullmatch(version))


def _package_dir(plugin_id: str, version: str) -> Path:
    if not _valid_catalog_identity(plugin_id, version):
        raise ValueError("invalid community plugin id/version")
    root = _community_root().resolve()
    target = (root / plugin_id / version).resolve()
    if not target.is_relative_to(root):
        raise ValueError("invalid community plugin id/version")
    return target


def _safe_legacy_relpath(rel_path: str) -> bool:
    if (
        not rel_path
        or rel_path.startswith(("/", "\\"))
        or "\\" in rel_path
        or ":" in rel_path
        or any(ord(ch) < 32 for ch in rel_path)
    ):
        return False
    parts = rel_path.split("/")
    return all(part not in ("", ".", "..") for part in parts)


async def _download_bytes_limited(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str] | None = None,
) -> bytes:
    """Download an archive with a hard byte cap instead of unbounded memory use."""
    chunks: list[bytes] = []
    total = 0
    async with client.stream("GET", url, headers=headers) as resp:
        resp.raise_for_status()
        async for chunk in resp.aiter_bytes(1024 * 1024):
            total += len(chunk)
            if total > _MAX_DOWNLOAD_BYTES:
                raise ValueError("plugin archive exceeds download size limit")
            chunks.append(chunk)
    return b"".join(chunks)


def _invalidate_cache() -> None:
    """Test hook — drop the in-memory catalog cache."""
    global _catalog_cache, _catalog_cache_ts
    _catalog_cache = None
    _catalog_cache_ts = 0.0


# ── Catalog fetch ────────────────────────────────────────────────────────────


def fetch_catalog() -> dict[str, Any]:
    """Return the community catalog dict (sync, 60s in-memory cache).

    Network/parse failure → ``{"plugins": [], "_fetch_error": ...}`` +
    warning; never raises.  The marker lets the UI show a stale-feed banner.
    """
    global _catalog_cache, _catalog_cache_ts
    now = time.monotonic()
    if _catalog_cache is not None and (now - _catalog_cache_ts) < _CACHE_TTL_SECONDS:
        return _catalog_cache

    try:
        with httpx.Client(timeout=15.0, verify=shared_ssl_context()) as c:
            resp = c.get(_catalog_url())
            if resp.status_code != 200:
                logger.warning("Community catalog non-200 status %d", resp.status_code)
                result = {"plugins": [], "_fetch_error": f"http {resp.status_code}"}
            else:
                try:
                    body = resp.json()
                except ValueError as exc:
                    logger.warning("Community catalog JSON parse error: %s", exc)
                    body = {"plugins": [], "_fetch_error": "bad json"}
                if not isinstance(body, dict) or not isinstance(body.get("plugins"), list):
                    logger.warning("Community catalog malformed shape")
                    body = {"plugins": [], "_fetch_error": "malformed"}
                result = body
    except httpx.HTTPError as exc:
        logger.warning("Community catalog network error: %s", exc)
        result = {"plugins": [], "_fetch_error": str(exc)}

    _catalog_cache = result
    _catalog_cache_ts = now
    return result


# ── sha256 (same algorithm as catalog scripts/update_index.py) ──────────────


def _package_sha256(pkg_dir: Path) -> str:
    """sha256 of sorted ``relpath:sha256(file)`` lines over the package dir."""
    lines: list[str] = []
    for file in sorted(pkg_dir.rglob("*")):
        if not file.is_file():
            continue
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        lines.append(f"{file.relative_to(pkg_dir).as_posix()}:{digest}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


# ── Install / uninstall ──────────────────────────────────────────────────────


async def install_community(
    plugin_id: str,
    version: str,
    *,
    client: httpx.AsyncClient | None = None,
    force: bool = False,
    approved_path: str | None = None,
    approved_sha256: str | None = None,
) -> dict[str, Any]:
    """Download + verify + atomically install a community plugin.

    Returns ``{"success": bool, "error"?: str}``; never raises.
    """
    if not _valid_catalog_identity(plugin_id, version):
        return {"success": False, "error": "invalid plugin id/version"}
    entry = _find_catalog_entry(fetch_catalog(), plugin_id, version)
    if entry is None:
        return {"success": False, "error": f"not in catalog: {plugin_id}@{version}"}

    expected_sha = entry.get("sha256", "")
    rel_path = entry.get("path", "")
    if not expected_sha or not rel_path or not _safe_legacy_relpath(str(rel_path)):
        return {"success": False, "error": "catalog entry missing or unsafe sha256/path"}
    expected_sha = str(expected_sha)
    rel_path = str(rel_path)
    if approved_path is not None and not isinstance(approved_path, str):
        return {"success": False, "error": "approved path binding must be a string"}
    if approved_sha256 is not None and not isinstance(approved_sha256, str):
        return {"success": False, "error": "approved sha256 binding must be a string"}
    if approved_path is not None and rel_path != approved_path:
        return {
            "success": False,
            "error": "catalog artifact path changed after approval",
            "reason": "catalog_binding_mismatch",
        }
    if approved_sha256 is not None and expected_sha.lower() != approved_sha256.lower():
        return {
            "success": False,
            "error": "catalog artifact sha256 changed after approval",
            "reason": "catalog_binding_mismatch",
        }

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=30.0)
    try:
        try:
            archive_bytes = await _download_bytes_limited(client, _REPO_ZIP_URL)  # type: ignore[arg-type]
        except (httpx.HTTPError, ValueError) as exc:
            return {"success": False, "error": f"download failed: {exc}"}

        tmp_dir = Path(tempfile.mkdtemp(prefix="stitch-community-"))
        try:
            try:
                with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
                    safe_extract_zip(zf, tmp_dir)
            except (zipfile.BadZipFile, OSError, ValueError) as exc:
                return {"success": False, "error": f"zip extract failed: {exc}"}

            top = _find_repo_root(tmp_dir)
            if top is None:
                return {"success": False, "error": "zip missing top-level dir"}
            src_pkg = top / rel_path
            if not src_pkg.is_dir():
                return {"success": False, "error": f"package path not in zip: {rel_path}"}

            manifest_path = src_pkg / "plugin.json"
            if not manifest_path.is_file():
                return {"success": False, "error": "package missing plugin.json"}
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                manifest = validate_manifest(raw)
            except Exception as exc:  # noqa: BLE001 — manifest parse
                return {"success": False, "error": f"manifest invalid: {exc}"}
            if manifest.id != plugin_id or manifest.version != version:
                return {"success": False, "error": "catalog id/version does not match package manifest"}

            actual_sha = _package_sha256(src_pkg)
            if actual_sha != expected_sha:
                return {
                    "success": False,
                    "error": f"sha256 mismatch: expected {expected_sha}, got {actual_sha}",
                }

            target = _package_dir(plugin_id, version)
            target.parent.mkdir(parents=True, exist_ok=True)
            staging = target.parent / f".{version}.tmp.{os.getpid()}"
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

            # Legacy catalog zips are mutable upstream artifacts.  Even though
            # catalog+bytes can be replaced consistently by a compromised
            # upstream, the local TOFU pin makes that byte replacement visible
            # instead of silently overwriting the first trusted install.
            from .pins import PinMismatchError, pin_reservation

            try:
                with pin_reservation(
                    plugin_id,
                    new_sha=actual_sha,
                    url=f"{_REPO_ZIP_URL}#{rel_path}",
                    force=force,
                ) as commit_pin:
                    shutil.copytree(src_pkg, staging)
                    try:
                        _atomic_replace_dir(staging, target)
                    except OSError as exc:
                        return {"success": False, "error": f"install rename failed: {exc}"}
                    commit_pin()
            except PinMismatchError as exc:
                return {"success": False, "error": str(exc), "reason": "pin_mismatch"}
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    finally:
        if own_client and client is not None:
            await client.aclose()

    logger.info("Community plugin installed: %s@%s", plugin_id, version)
    return {"success": True}


def _find_catalog_entry(
    catalog: dict[str, Any], plugin_id: str, version: str
) -> dict[str, Any] | None:
    for entry in catalog.get("plugins", []):
        if not isinstance(entry, dict):
            continue
        if entry.get("id") == plugin_id and entry.get("version") == version:
            return entry
    return None


def _community_pkg_auth_token(url: str) -> str | None:
    """Dist Bearer token for downloads from OUR server's ``/community-pkg/``.

    Returns None for any other URL so the activation token is never leaked
    to third-party hosts, and None when not activated (the download will
    fail upstream with 401).
    """
    base = server_url()
    if not base or not url.startswith(f"{base}/community-pkg/"):
        return None
    state = ActivationService().load()
    return state.token if state is not None else None


def _safe_semver(version: str) -> tuple:
    """Parse semver, returning (0,0,0) on failure (sorts oldest)."""
    try:
        return semver_sort_key(version)
    except ValueError:
        return (0, 0, 0, 0, ())


# ── Source-index (v2 catalog entries) ─────────────────────────────────────────
#
# A catalog entry MAY carry a ``source`` field pointing at a git repo or a
# release tarball instead of the legacy zip-hosting path.  When ``source``
# is present, install delegates to ``sources.install_from_source`` (reusing
# the existing git/release machinery) and the TOFU pin is recorded.


def _parse_source(entry: dict[str, Any]) -> dict[str, Any]:
    """Parse the ``source`` field from a catalog entry.

    Returns a dict with ``kind`` describing the source:
      - ``{"kind": "none"}`` — legacy zip entry (no ``source`` field).
      - ``{"kind": "git", "url": str, "ref": str}`` — git source.
      - ``{"kind": "release", "url": str, "sha256": str}`` — release source.
      - ``{"kind": "malformed", "reason": str}`` — malformed source; the
        entry is listed but install is refused with a clear reason.
    """
    source = entry.get("source")
    if source is None:
        return {"kind": "none"}
    if not isinstance(source, dict):
        return {"kind": "malformed", "reason": "source must be an object"}
    stype = source.get("type")
    if stype == "git":
        url = source.get("url")
        if not url or not isinstance(url, str):
            return {"kind": "malformed", "reason": "git source requires url"}
        ref = source.get("ref", "main")
        if not isinstance(ref, str):
            return {"kind": "malformed", "reason": "git source ref must be a string"}
        return {"kind": "git", "url": url, "ref": ref}
    if stype == "release":
        url = source.get("url")
        sha256 = source.get("sha256")
        if not url or not isinstance(url, str):
            return {"kind": "malformed", "reason": "release source requires url"}
        if (
            not sha256
            or not isinstance(sha256, str)
            or len(sha256) != 64
            or not all(c in "0123456789abcdef" for c in sha256.lower())
        ):
            return {"kind": "malformed", "reason": "release source requires sha256 (hex64)"}
        return {"kind": "release", "url": url, "sha256": sha256}
    return {"kind": "malformed", "reason": f"unknown source type: {stype!r}"}


def list_community_plugins() -> list[dict[str, Any]]:
    """Return catalog entries enriched with ``sourceType`` + ``sourceUrl``.

    Each entry gains:
      - ``sourceType``: ``"git"`` | ``"release"`` | ``"zip-legacy"`` |
        ``"malformed"``.
      - ``sourceUrl``: the git/release URL, or ``None`` for legacy/malformed.
    """
    catalog = fetch_catalog()
    out: list[dict[str, Any]] = []
    for entry in catalog.get("plugins", []):
        if not isinstance(entry, dict):
            continue
        enriched = dict(entry)
        parsed = _parse_source(entry)
        if parsed["kind"] == "git":
            enriched["sourceType"] = "git"
            enriched["sourceUrl"] = parsed["url"]
        elif parsed["kind"] == "release":
            enriched["sourceType"] = "release"
            enriched["sourceUrl"] = parsed["url"]
        elif parsed["kind"] == "malformed":
            enriched["sourceType"] = "malformed"
            enriched["sourceUrl"] = None
        else:
            enriched["sourceType"] = "zip-legacy"
            enriched["sourceUrl"] = None
        enriched["status"] = entry.get("status", "active")
        if entry.get("upstream") is not None:
            enriched["upstream"] = entry["upstream"]
        out.append(enriched)
    return out


async def install_community_plugin(
    plugin_id: str,
    version: str,
    *,
    force: bool = False,
    trust: bool = False,
    approved_path: str | None = None,
    approved_sha256: str | None = None,
    approved_commit_sha: str | None = None,
    approved_release_url: str | None = None,
    approved_release_sha256: str | None = None,
) -> dict[str, Any]:
    """Install a community plugin by id + version (source-index aware).

    For entries with a ``source`` field: build a :class:`PluginSourceSpec`
    and delegate to :func:`sources.install_from_source` (reusing the
    existing git/release machinery + trust gates).  The TOFU pin is checked
    and recorded via :mod:`pins` — pin-first: for git sources the resolved
    commit SHA is verified against the pin store BEFORE any bytes are
    written into ``plugins-local/``, so a mismatch never overwrites (or
    destroys) the prior trusted install.

    For legacy entries (no ``source``): fall back to the zip-based
    :func:`install_community` flow unchanged.

    Params:
        plugin_id: catalog plugin id.
        version: catalog plugin version.
        force: TOFU pin override — accept a changed pin (names both shas
            in the error when not set).
        trust: admin override for the dev-tier gate (git mode only —
            mirrors the ``--trust`` CLI flag).
        approved_path / approved_sha256: optional legacy-catalog artifact
            binding carried through from an operator approval.  When present,
            the catalog entry must still contain exactly those values.
        approved_commit_sha: optional approved git commit.  Git execution
            checks out this commit and verifies the post-clone HEAD against it.

    Returns ``{"success": bool, "error"?: str}`` (or the install_from_source
    result dict on success); never raises.
    """
    if not _valid_catalog_identity(plugin_id, version):
        return {"success": False, "error": "invalid plugin id/version"}
    if approved_commit_sha is not None and not (
        isinstance(approved_commit_sha, str)
        and len(approved_commit_sha) == 40
        and all(ch in "0123456789abcdef" for ch in approved_commit_sha.lower())
    ):
        return {
            "success": False,
            "error": "approved commit binding is not a valid commit SHA",
            "reason": "bad_approved_commit",
        }
    entry = _find_catalog_entry(fetch_catalog(), plugin_id, version)
    if entry is None:
        return {"success": False, "error": f"not in catalog: {plugin_id}@{version}"}

    if entry.get("status") == "archived":
        return {
            "success": False,
            "error": (
                f"plugin {plugin_id}@{version} is archived in the catalog — "
                "installs are closed; already installed copies keep working"
            ),
        }

    parsed = _parse_source(entry)

    if parsed["kind"] == "none":
        # Legacy zip flow.  When the security guard approved a catalog-bound
        # artifact, require the entry selected now to have the same path+sha256
        # and then use those copied strings for the rest of the install.
        binding_kwargs: dict[str, Any] = {}
        if approved_path is not None:
            binding_kwargs["approved_path"] = approved_path
        if approved_sha256 is not None:
            binding_kwargs["approved_sha256"] = approved_sha256
        return await install_community(
            plugin_id,
            version,
            force=force,
            **binding_kwargs,
        )

    if parsed["kind"] == "malformed":
        return {
            "success": False,
            "error": f"catalog entry has malformed source: {parsed['reason']}",
        }

    # Source-index install: delegate to install_from_source.
    from .pins import PinMismatchError, pin_reservation
    from .sources import PluginSourceSpec, install_from_source

    if parsed["kind"] == "git":
        checkout_ref = parsed["ref"]
        if approved_commit_sha is not None:
            # The guard resolved the mutable catalog ref for approval.  Execute
            # against that exact commit instead of cloning whatever the mutable
            # ref happens to mean after approval; ``install_from_source`` also
            # verifies the post-clone HEAD against ``expected_commit_sha`` as a
            # fail-closed backstop.
            checkout_ref = approved_commit_sha.lower()
        spec = PluginSourceSpec(
            type="git",
            url=parsed["url"],
            ref=checkout_ref,
            expected_commit_sha=approved_commit_sha.lower() if approved_commit_sha else None,
        )
        pin_url = parsed["url"]
    else:  # release
        if approved_release_url is not None and parsed["url"] != approved_release_url:
            return {
                "success": False,
                "error": "catalog release URL changed after approval",
                "reason": "catalog_binding_mismatch",
            }
        if approved_release_sha256 is not None and parsed["sha256"].lower() != approved_release_sha256.lower():
            return {
                "success": False,
                "error": "catalog release sha256 changed after approval",
                "reason": "catalog_binding_mismatch",
            }
        spec = PluginSourceSpec(
            type="release",
            url=parsed["url"],
            expected_sha256=parsed["sha256"],
            auth_token=_community_pkg_auth_token(parsed["url"]),
        )
        pin_url = parsed["url"]

    # Release mode: the pin (sha256) is known upfront.  Hold the TOFU
    # reservation across the install, but record it only after success so a
    # failed first install cannot poison future installs of the same plugin.
    if parsed["kind"] == "release":
        try:
            with pin_reservation(
                plugin_id,
                new_sha=parsed["sha256"],
                url=pin_url,
                force=force,
            ) as commit_pin:
                result = await install_from_source(spec, trust=trust)
                if result.get("success"):
                    commit_pin()
                return result
        except PinMismatchError as exc:
            return {"success": False, "error": str(exc)}

    # Git mode: the pin (commit SHA) is only known after clone.  The pin_gate
    # closure is invoked by install_from_source AFTER the clone resolves the
    # SHA but BEFORE anything is written into plugins-local.  The reservation
    # stays held for the remainder of the install and is committed only on
    # success.
    reservation: dict[str, Any] = {}

    def _pin_gate(pinned_sha: str) -> str | None:
        cm = pin_reservation(
            plugin_id,
            new_sha=pinned_sha,
            url=pin_url,
            force=force,
        )
        try:
            commit = cm.__enter__()
        except PinMismatchError as exc:
            return str(exc)
        reservation["cm"] = cm
        reservation["commit"] = commit
        return None

    try:
        result = await install_from_source(spec, trust=trust, pin_gate=_pin_gate)
        if result.get("success") and "commit" in reservation:
            reservation["commit"]()
        return result
    finally:
        cm = reservation.get("cm")
        if cm is not None:
            cm.__exit__(None, None, None)


async def fetch_server_catalog() -> dict[str, Any]:
    """GET the distribution server's public ``/catalog``; never raises.

    The server merges approved community submissions there (Feature 2) with
    a release ``source`` pointing at ``/community-pkg/{id}/{version}``.
    """
    from .sync import PluginSyncService

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            sync = PluginSyncService(ActivationService(), client=client)
            return await sync.fetch_public_catalog()
    except Exception as exc:  # noqa: BLE001 — catalog failures degrade to empty
        logger.warning("Server catalog fetch failed: %s", exc)
        return {"plugins": []}


async def install_server_community(
    plugin_id: str,
    version: str | None = None,
    *,
    force: bool = False,
    approved_release_url: str | None = None,
    approved_release_sha256: str | None = None,
) -> dict[str, Any]:
    """Install a server-approved community plugin (Feature 2).

    Looks the entry up in the distribution server's ``/catalog``, builds the
    release :class:`PluginSourceSpec` with the activation Bearer token
    attached (``/community-pkg/`` requires it, OC5), and runs the same TOFU
    + install_from_source pipeline as :func:`install_community_plugin`.

    ``version=None`` picks the latest approved version by semver (OC9).
    """
    catalog = await fetch_server_catalog()
    if version is None:
        versions = [
            str(e.get("version", ""))
            for e in catalog.get("plugins", [])
            if isinstance(e, dict) and str(e.get("id", "")) == plugin_id
        ]
        if not versions:
            return {"success": False, "error": f"not in server catalog: {plugin_id}"}
        version = max(versions, key=_safe_semver)
    entry = _find_catalog_entry(catalog, plugin_id, version)
    if entry is None:
        return {"success": False, "error": f"not in server catalog: {plugin_id}@{version}"}
    parsed = _parse_source(entry)
    if parsed["kind"] != "release":
        return {
            "success": False,
            "error": f"server catalog entry has no release source: {plugin_id}@{version}",
        }
    if approved_release_url is not None and parsed["url"] != approved_release_url:
        return {
            "success": False,
            "error": "server catalog release URL changed after approval",
            "reason": "catalog_binding_mismatch",
        }
    if approved_release_sha256 is not None and parsed["sha256"].lower() != approved_release_sha256.lower():
        return {
            "success": False,
            "error": "server catalog release sha256 changed after approval",
            "reason": "catalog_binding_mismatch",
        }

    from .pins import PinMismatchError, pin_reservation

    expected_sha = parsed["sha256"]
    url = parsed["url"]
    token = _community_pkg_auth_token(url)
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    tmp_dir = Path(tempfile.mkdtemp(prefix="stitch-server-community-"))
    try:
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                data = await _download_bytes_limited(client, url, headers=headers)
        except (httpx.HTTPError, ValueError) as exc:
            return {"success": False, "error": f"download failed: {exc}"}

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                safe_extract_zip(zf, tmp_dir)
        except (zipfile.BadZipFile, OSError, ValueError) as exc:
            return {"success": False, "error": f"zip extract failed: {exc}"}

        src_pkg = _find_package_in_extract(tmp_dir)
        if src_pkg is None:
            return {"success": False, "error": "package missing plugin.json"}
        try:
            manifest = validate_manifest(
                json.loads((src_pkg / "plugin.json").read_text(encoding="utf-8-sig"))
            )
        except Exception as exc:  # noqa: BLE001 — manifest parse
            return {"success": False, "error": f"manifest invalid: {exc}"}
        if manifest.id != plugin_id or manifest.version != version:
            return {"success": False, "error": "catalog id/version does not match package manifest"}

        # Integrity: the catalog sha256 is the canonical package hash (same
        # algorithm the server computed at approve), verified post-extract —
        # NOT sha256 of the raw archive bytes.
        actual_sha = _package_sha256(src_pkg)
        if actual_sha != expected_sha:
            return {
                "success": False,
                "error": f"sha256 mismatch: expected {expected_sha}, got {actual_sha}",
                "reason": "checksum_mismatch",
            }

        # TOFU gate against the verified canonical hash before installing;
        # record only after the atomic install succeeds.
        try:
            with pin_reservation(plugin_id, new_sha=actual_sha, url=url, force=force) as commit_pin:
                target = _package_dir(plugin_id, version)
                target.parent.mkdir(parents=True, exist_ok=True)
                staging = target.parent / f".{version}.tmp.{os.getpid()}"
                if staging.exists():
                    shutil.rmtree(staging, ignore_errors=True)
                shutil.copytree(src_pkg, staging)
                try:
                    _atomic_replace_dir(staging, target)
                except OSError as exc:
                    return {"success": False, "error": f"install rename failed: {exc}"}
                commit_pin()
        except PinMismatchError as exc:
            return {"success": False, "error": str(exc)}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    logger.info("Server community plugin installed: %s@%s", plugin_id, version)
    return {"success": True, "plugin_id": plugin_id, "version": version}


def _find_package_in_extract(root: Path) -> Path | None:
    """Locate the package dir (containing plugin.json) in an extracted zip.

    ``/community-pkg`` serves the package contents at the archive root, but a
    single top-level wrapper dir is tolerated (folder-zipped packages).
    """
    if (root / "plugin.json").is_file():
        return root
    entries = [e for e in root.iterdir() if e.is_dir() and not e.name.startswith(".")]
    if len(entries) == 1 and (entries[0] / "plugin.json").is_file():
        return entries[0]
    return None


def _find_repo_root(extract_dir: Path) -> Path | None:
    entries = [p for p in extract_dir.iterdir() if p.is_dir()]
    return entries[0] if len(entries) == 1 else None


def _atomic_replace_dir(src: Path, dst: Path) -> None:
    if dst.exists():
        old = dst.parent / f"{dst.name}.old.{os.getpid()}"
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
        os.rename(dst, old)
        try:
            os.replace(src, dst)
        except OSError:
            os.rename(old, dst)
            raise
        shutil.rmtree(old, ignore_errors=True)
    else:
        os.replace(src, dst)


def uninstall_community(plugin_id: str, version: str | None = None) -> dict[str, Any]:
    """Remove a community plugin (one version, or all versions when None)."""
    from autoreg.plugin.manifest import _PLUGIN_ID_RE

    if not _PLUGIN_ID_RE.fullmatch(plugin_id):
        return {"success": False, "error": "invalid plugin id"}
    if version is not None and (not version or ".." in version or "/" in version or "\\" in version):
        return {"success": False, "error": "invalid plugin version"}
    base = _community_root().resolve()
    root = (base / plugin_id).resolve()
    try:
        root.relative_to(base)
    except ValueError:
        return {"success": False, "error": "invalid plugin id"}
    if not root.is_dir():
        return {"success": False, "error": "not installed"}
    if version is None:
        shutil.rmtree(root, ignore_errors=True)
        return {"success": True}
    target = (root / version).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return {"success": False, "error": "invalid plugin version"}
    if not target.is_dir():
        return {"success": False, "error": f"version {version} not installed"}
    shutil.rmtree(target, ignore_errors=True)
    if root.is_dir() and not any(root.iterdir()):
        root.rmdir()
    return {"success": True}


def list_installed_community() -> list[dict[str, Any]]:
    """Return ``[{id, version, services, name}]`` for installed community plugins."""
    root = _community_root()
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for plugin_dir in sorted(root.iterdir()):
        if not plugin_dir.is_dir():
            continue
        for version_dir in sorted(plugin_dir.iterdir()):
            if not version_dir.is_dir():
                continue
            info = _read_package_info(version_dir)
            if info is not None:
                out.append(
                    {
                        "id": plugin_dir.name,
                        "version": version_dir.name,
                        "services": info["services"],
                        "name": info["name"],
                    }
                )
    return out


def _read_package_info(pkg_dir: Path) -> dict[str, Any] | None:
    manifest_path = pkg_dir / "plugin.json"
    if not manifest_path.is_file():
        return None
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        manifest = validate_manifest(raw)
    except Exception:  # noqa: BLE001 — skip corrupt
        return None
    services = [manifest.service]
    for s in manifest.services:
        if s not in services:
            services.append(s)
    return {"services": services, "name": manifest.name}
