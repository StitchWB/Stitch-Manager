"""Community plugin commands — catalog browse, install/uninstall, author submit.

Wires the community channel (catalog + install/uninstall) to the command
registry.  The ``submit_for_review`` command implements the GitHub PR flow:
fork the catalog repo, push the 4 package files to a branch, open a PR.

Token is never logged or persisted — it is used only for the duration of
the request and dropped.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import httpx

from autoreg.plugin.layout import plugins_local_dir, resolve_link
from autoreg.plugin.manifest import _PLUGIN_ID_RE, validate_manifest
from stitch_backend.core.command_registry import register_command

from .community import (
    install_community_plugin,
    list_community_plugins,
    list_installed_community,
    uninstall_community,
)
from .github_pr import submit_catalog_pr

logger = logging.getLogger(__name__)

_PACKAGE_FILES = ("plugin.json", "scenario.json", "selectors.json", "profile.json")


@register_command("get_community_catalog", readonly=True)
async def cmd_get_community_catalog(params: dict) -> dict:
    """Browse the community plugin catalog (source-index aware).

    Each entry is enriched with ``sourceType`` (``"git"`` / ``"release"`` /
    ``"zip-legacy"`` / ``"malformed"``) and ``sourceUrl`` for the UI.
    """
    return {"plugins": list_community_plugins()}


@register_command("install_community_plugin", admin_only=True, risk_categories=("control_plane_mutation", "execution"), approval_class="digest")
async def cmd_install_community_plugin(params: dict) -> dict:
    """Install a community plugin by id + version.

    For source-index entries (``source`` field): delegates to
    :func:`community.install_community_plugin` which builds a
    :class:`PluginSourceSpec` and calls :func:`sources.install_from_source`
    with the existing trust gates.  The TOFU pin is checked + recorded.

    For legacy entries: falls back to the zip-based flow unchanged.

    Params:
        id: plugin id.
        version: plugin version.
        force: TOFU pin override — accept a changed pin (names both shas
            in the error when not set).
        trust: admin override for the dev-tier gate (git mode only).
    """
    plugin_id = str(params.get("id", ""))
    version = str(params.get("version", ""))
    if not plugin_id or not version:
        return {"success": False, "error": "id and version required"}
    force = bool(params.get("force", False))
    trust = bool(params.get("trust", False))
    binding_kwargs: dict[str, Any] = {}
    if isinstance(params.get("catalogPath"), str):
        binding_kwargs["approved_path"] = params["catalogPath"]
    if isinstance(params.get("catalogSha256"), str):
        binding_kwargs["approved_sha256"] = params["catalogSha256"]
    if isinstance(params.get("approvedCommitSha"), str):
        binding_kwargs["approved_commit_sha"] = params["approvedCommitSha"]
    if isinstance(params.get("catalogReleaseUrl"), str):
        binding_kwargs["approved_release_url"] = params["catalogReleaseUrl"]
    if isinstance(params.get("catalogReleaseSha256"), str):
        binding_kwargs["approved_release_sha256"] = params["catalogReleaseSha256"]
    return await install_community_plugin(
        plugin_id,
        version,
        force=force,
        trust=trust,
        **binding_kwargs,
    )


@register_command("uninstall_community_plugin", admin_only=True, risk_categories=("control_plane_mutation",), approval_class="once")
async def cmd_uninstall_community_plugin(params: dict) -> dict:
    """Uninstall a previously installed community plugin."""
    plugin_id = str(params.get("id", ""))
    version = params.get("version")
    if not plugin_id:
        return {"success": False, "error": "id required"}
    ver = str(version) if version is not None else None
    return uninstall_community(plugin_id, ver)


@register_command("list_installed_community", readonly=True)
async def cmd_list_installed_community(params: dict) -> dict:
    """List community plugins currently installed locally."""
    return {"packages": list_installed_community()}


@register_command("list_local_packages", readonly=True)
async def cmd_list_local_packages(params: dict) -> dict:
    """Scan plugins-local for author dev packages (``.stitch-link`` followed)."""
    root = plugins_local_dir()
    if not root.is_dir():
        return {"packages": []}
    out: list[dict[str, Any]] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        entry = resolve_link(entry)
        manifest_path = entry / "plugin.json"
        if not manifest_path.is_file():
            continue
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            manifest = validate_manifest(raw)
        except Exception:  # noqa: BLE001 — skip corrupt
            continue
        services = [manifest.service]
        for s in manifest.services:
            if s not in services:
                services.append(s)
        out.append(
            {
                "id": manifest.id,
                "name": manifest.name,
                "version": manifest.version,
                "services": services,
                "path": str(entry),
            }
        )
    return {"packages": out}


@register_command("submit_for_review")
async def cmd_submit_for_review(params: dict) -> dict:
    """Submit a local package for review via GitHub PR.

    Flow: GET /user → ensure fork → branch from catalog main → PUT 4 files
    → POST pulls.  Token is never logged or persisted.
    """
    package_id = str(params.get("package_id", ""))
    token = str(params.get("github_token", ""))
    if not package_id or not token or not _PLUGIN_ID_RE.fullmatch(package_id):
        return {"success": False, "error": "valid package_id and github_token required"}

    root = plugins_local_dir().resolve()
    pkg_dir = (root / package_id).resolve()
    if not pkg_dir.is_relative_to(root):
        return {"success": False, "error": "valid package_id required"}
    if not pkg_dir.is_dir():
        return {"success": False, "error": f"local package not found: {package_id}"}

    manifest_path = pkg_dir / "plugin.json"
    if not manifest_path.is_file():
        return {"success": False, "error": "package missing plugin.json"}
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        manifest = validate_manifest(raw)
    except Exception as exc:  # noqa: BLE001 — manifest parse
        return {"success": False, "error": f"manifest invalid: {exc}"}

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    branch = f"submit/{manifest.id}-{manifest.version}"
    rel_path = f"plugins/{manifest.id}/{manifest.version}"
    files = []
    if manifest.kind == "service":
        # Service plugins ship code (.py, manifest, i18n bundles, etc.) —
        # include the whole package dir.  Skip __pycache__ and hidden files.
        for walk_root, dirnames, filenames in os.walk(pkg_dir):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for fname in filenames:
                if fname.startswith("."):
                    continue
                fpath = Path(walk_root) / fname
                rel = fpath.relative_to(pkg_dir)
                files.append((f"{rel_path}/{rel.as_posix()}", fpath.read_bytes()))
    else:
        # Data plugins: fixed 4-file list (scenario/selectors/profile/manifest).
        for fname in _PACKAGE_FILES:
            fpath = pkg_dir / fname
            if not fpath.is_file():
                continue
            files.append((f"{rel_path}/{fname}", fpath.read_bytes()))

    pr_body = f"Submitting plugin `{manifest.id}` v{manifest.version} for review."

    try:
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as client:
            return await submit_catalog_pr(
                client,
                files=files,
                branch=branch,
                pr_title=f"plugin: {manifest.id}@{manifest.version}",
                pr_body=pr_body,
            )
    except httpx.HTTPError as exc:
        return {"success": False, "error": f"github api error: {exc}"}
