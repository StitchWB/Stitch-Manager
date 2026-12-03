"""Security guard runtime: policy config, event journal, notifications."""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from pathlib import Path

from stitch_backend.config import _app_data_dir
from stitch_backend.core.event_bus import event_bus
from stitch_backend.database import run_in_read_session, run_in_session
from stitch_backend.domains.settings.service import SettingsService

from .approvals import (
    _artifact_digests,
    action_fingerprint,
    active_rejection,
    approve_pending,
    consume_approved,
    continuation_status,
    list_pending,
    pending_rate_exceeded,
    queue_pending,
    reject_pending,
)
from .artifact_binding import attach_artifact_binding, strip_artifact_binding
from .policy import (
    _CONTROL_PLANE_COMMANDS,
    _SECRET_ACCESS_COMMANDS,
    Assessment,
    Decision,
    GuardMode,
    Severity,
    _canonical_policy_command_name,
    assess_command,
    compact_params,
    parse_mode,
)

logger = logging.getLogger(__name__)

_MODE_KEY = "security.guard.mode"
_NOTIFY_UI_KEY = "security.guard.notify_ui"
_NOTIFY_LOG_KEY = "security.guard.notify_log"
_MIN_SEVERITY_KEY = "security.guard.min_severity"
_NOTIFY_UI_SEVERITY_KEY = "security.guard.notify_ui_severity"

# Commands for which an internal guard failure must not become an allow.
# This is a conservative fallback for error paths; normal classification is
# still centralized in policy.py.
_SENSITIVE_FALLBACK_COMMANDS = {
    "run_python_script",
    "start_python_job",
    "bulk_export_accounts",
    "install_local_plugin",
    "install_marketplace_plugin",
    "write_file",
    "delete_file",
    "update_settings",
}
_CACHE_TTL_SECONDS = 2.0
_MAX_EVENTS = 1000

_cache_until = 0.0
_cache: dict[str, Any] | None = None
_last_good_config: dict[str, Any] | None = None


def _events_path() -> Path:
    root = cast("Path", _app_data_dir()) / "stitch-manager"
    root.mkdir(parents=True, exist_ok=True)
    return root / "security-guard-events.ndjson"


async def get_config() -> dict[str, Any]:
    global _cache_until, _cache, _last_good_config
    now = time.monotonic()
    if _cache is not None and now < _cache_until:
        return dict(_cache)

    async def _read(session):
        return await SettingsService(session).get_all()

    try:
        settings = await run_in_read_session(_read)
    except Exception:
        logger.exception("security guard config read failed; using last known restrictive config")
        if _last_good_config is not None:
            return dict(_last_good_config)
        return {
            "mode": GuardMode.ALARM,
            "notifyUi": True,
            "notifyLog": True,
            "minSeverity": "medium",
            "notifyUiSeverity": "high",
        }
    cfg = {
        "mode": parse_mode(settings.get(_MODE_KEY, "monitor")),
        "notifyUi": bool(settings.get(_NOTIFY_UI_KEY, True)),
        "notifyLog": bool(settings.get(_NOTIFY_LOG_KEY, True)),
        "minSeverity": str(settings.get(_MIN_SEVERITY_KEY, "medium")).lower(),
        # Journal retention and UI interruption are deliberately separate
        # thresholds.  Medium plugin/settings mutations are worth auditing, but
        # interrupting the operator for every one recreates the approval-fatigue
        # problem the taxonomy split is meant to solve.  High+ remains the
        # default attention boundary because those events can require approval
        # or immediate operator review.
        "notifyUiSeverity": str(settings.get(_NOTIFY_UI_SEVERITY_KEY, "high")).lower(),
    }
    _cache = cfg
    _last_good_config = dict(cfg)
    _cache_until = now + _CACHE_TTL_SECONDS
    return dict(cfg)


async def set_config(
    *,
    mode: str | None = None,
    notify_ui: bool | None = None,
    notify_log: bool | None = None,
    min_severity: str | None = None,
    notify_ui_severity: str | None = None,
) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    if mode is not None:
        updates[_MODE_KEY] = parse_mode(mode).value
    if notify_ui is not None:
        updates[_NOTIFY_UI_KEY] = notify_ui
    if notify_log is not None:
        updates[_NOTIFY_LOG_KEY] = notify_log
    if min_severity is not None:
        if min_severity not in {s.value for s in Severity}:
            raise ValueError("minSeverity must be low, medium, high, or critical")
        updates[_MIN_SEVERITY_KEY] = min_severity
    if notify_ui_severity is not None:
        if notify_ui_severity not in {s.value for s in Severity}:
            raise ValueError("notifyUiSeverity must be low, medium, high, or critical")
        updates[_NOTIFY_UI_SEVERITY_KEY] = notify_ui_severity

    async def _write(session):
        return await SettingsService(session).update(updates)

    await run_in_session(_write)
    global _cache_until
    _cache_until = 0.0
    return await get_config()


def _severity_rank(value: str) -> int:
    order = {s.value: i for i, s in enumerate(Severity)}
    return order.get(value, 0)


def _read_events(limit: int = 100) -> list[dict[str, Any]]:
    path = _events_path()
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    events: list[dict[str, Any]] = []
    for line in lines:
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(events))


def _append_event(event: dict[str, Any]) -> None:
    path = _events_path()
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) > _MAX_EVENTS * 2:
            path.write_text("\n".join(lines[-_MAX_EVENTS:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def websocket_safe_event(event: dict[str, Any]) -> dict[str, Any]:
    """Return the broadcast-safe subset of a guard event.

    Full redacted parameter summaries remain available through the admin-only
    ``security_guard_events`` command.  They are deliberately not broadcast:
    the event socket is shared by all connected frontend clients.
    """
    return {
        key: event.get(key)
        for key in (
            "id",
            "timestamp",
            "command",
            "severity",
            "categories",
            "reason",
            "decision",
            "mode",
            "callerRole",
            "approvalId",
        )
    }


def approval_broadcast_view(record: dict[str, Any]) -> dict[str, Any]:
    """Broadcast-safe approval metadata without parameter details."""
    return {
        key: record.get(key)
        for key in (
            "id",
            "command",
            "callerRole",
            "callerUserId",
            "callerUsername",
            "severity",
            "categories",
            "reason",
            "createdAt",
            "lastSeenAt",
            "attempts",
            "status",
            "approvedAt",
            "rejectedAt",
            "expiresAt",
        )
    }


async def record_event(
    name: str,
    params: dict[str, Any],
    caller_role: str | None,
    assessment: Assessment,
    mode: GuardMode,
) -> dict[str, Any]:
    event = {
        "id": str(uuid.uuid4()),
        "timestamp": datetime.now(UTC).isoformat(),
        "command": name,
        "severity": assessment.severity.value,
        "categories": list(assessment.categories),
        "reason": assessment.reason,
        "decision": assessment.decision.value,
        "mode": mode.value,
        "callerRole": caller_role,
        "approvalId": assessment.approval_id,
        "paramsSummary": compact_params(params),
    }
    try:
        _append_event(event)
    except OSError:
        logger.warning("Security guard event journal write failed", exc_info=True)
    try:
        from stitch_backend.domains.security_audit.journal import record_audit_event

        _caller_user_id = params.get("_caller_user_id")
        record_audit_event(
            "guard.decision",
            actor_role=caller_role,
            actor_user_id=_caller_user_id if isinstance(_caller_user_id, int) else None,
            actor_username=params.get("_caller_username") if isinstance(params.get("_caller_username"), str) else None,
            command=name,
            decision=assessment.decision.value,
            outcome=assessment.decision.value,
            target=str(assessment.approval_id) if assessment.approval_id else None,
            provenance={"source": "security_guard", "guardEventId": event["id"]},
            detail={
                "severity": assessment.severity.value,
                "categories": list(assessment.categories),
                "reason": assessment.reason,
                "mode": mode.value,
            },
        )
    except Exception:
        # Audit is best-effort: it must never break the guarded command path.
        logger.debug("security audit recording skipped for guard event", exc_info=True)
    cfg = await get_config()
    if cfg["notifyLog"]:
        log = logger.warning if assessment.severity in {Severity.HIGH, Severity.CRITICAL} else logger.info
        log(
            "security-guard %s %s: %s (%s)",
            assessment.severity.value,
            name,
            assessment.reason,
            assessment.decision.value,
        )
    if cfg["notifyUi"] and _severity_rank(assessment.severity.value) >= _severity_rank(str(cfg.get("notifyUiSeverity", "high"))):
        try:
            await event_bus.emit("security.guard.alert", websocket_safe_event(event))
        except Exception:
            # UI notification is observability, not enforcement: it must never
            # change the effective guard decision of the command in flight.
            logger.warning("security guard UI notification failed", exc_info=True)
    return event


def catalog_install_binding_params(
    name: str,
    params: dict[str, Any],
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Bind catalog-mediated installs to the currently selected remote artifact.

    Marketplace/community install commands carry only ``id``/``version``.  Without
    resolving the catalog entry, an approval would be for a mutable indirection
    rather than for the artifact bytes/ref that will be installed.  Resolution
    failure is explicit (``artifactBindingError``) so the guard can fail closed
    instead of queueing that bare mutable indirection.
    """
    if name not in {"install_marketplace_plugin", "install_community_plugin"}:
        return params

    def unbound(reason: str) -> dict[str, Any]:
        bound = dict(params)
        bound["artifactBindingError"] = reason
        return bound

    try:
        from stitch_backend.domains.plugin_distribution.community import (
            _find_catalog_entry,
            _parse_source,
            _safe_semver,
            fetch_catalog,
        )

        plugin_id = str(params.get("id", ""))
        if not plugin_id:
            return unbound("catalog plugin id is missing")
        version = params.get("version")
        if catalog is None:
            catalog = fetch_catalog()
        if name == "install_marketplace_plugin":
            if str(params.get("source", "")) != "community":
                return params
            versions = [
                str(e.get("version", ""))
                for e in catalog.get("plugins", [])
                if isinstance(e, dict) and str(e.get("id", "")) == plugin_id
            ]
            if not versions:
                return unbound("community catalog entry could not be resolved")
            version = max(versions, key=_safe_semver)
        if version is None:
            return unbound("catalog plugin version is missing")
        entry = _find_catalog_entry(catalog, plugin_id, str(version))
        if entry is None:
            return unbound("community catalog entry could not be resolved")
        parsed = _parse_source(entry)
        if parsed.get("kind") == "malformed":
            return unbound(f"community catalog source is malformed: {parsed.get('reason', 'unknown')}")

        bound = dict(params)
        bound["catalogSourceKind"] = str(parsed.get("kind", "unknown"))
        if parsed.get("kind") == "git":
            bound["url"] = parsed["url"]
            bound["ref"] = parsed["ref"]
        elif parsed.get("kind") == "release":
            bound["release"] = str(version)
            bound["expected_sha256"] = parsed["sha256"]
            bound["url"] = parsed["url"]
        elif parsed.get("kind") == "none":
            # Legacy zip entries have no source object.  Their mutable catalog
            # indirection is the pair (archive member path, canonical package
            # sha256), so both values must become approval fingerprint material.
            # They are deliberately not named plain ``path``: that key is used
            # for local artifact digests and must never cause a catalog-relative
            # member path to be interpreted as a local filesystem path.
            rel_path = entry.get("path")
            sha256 = entry.get("sha256")
            if not isinstance(rel_path, str) or not rel_path:
                return unbound("legacy community catalog entry has no package path")
            if not isinstance(sha256, str) or not sha256:
                return unbound("legacy community catalog entry has no package sha256")
            bound["catalogPath"] = rel_path
            bound["catalogSha256"] = sha256
        else:
            return unbound("community catalog source kind is unknown")
        return bound
    except Exception as exc:
        logger.debug("catalog artifact binding resolution failed for %s", name, exc_info=True)
        return unbound(f"community catalog resolution failed: {type(exc).__name__}")


async def resolve_catalog_install_binding_params(name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Resolve marketplace/catalog artifact identity before approval queueing.

    ``install_marketplace_plugin(source='community')`` falls back at execution
    time from the GitHub community catalog to the distribution server's
    approved-community catalog.  Official installs resolve the distribution
    manifest's concrete package identity.  Any failure is represented as
    ``artifactBindingError`` so the caller can block rather than approving a
    mutable plugin-id indirection.
    """
    if name == "install_marketplace_plugin" and str(params.get("source", "")) == "official":
        try:
            from stitch_backend.domains.plugin_distribution.marketplace_commands import (
                resolve_official_install_identity,
            )

            identity = await resolve_official_install_identity(str(params.get("id", "")))
            bound = dict(params)
            bound.update(identity)
            return bound
        except Exception as exc:
            logger.debug("official artifact binding resolution failed", exc_info=True)
            bound = dict(params)
            bound["artifactBindingError"] = (
                f"official artifact identity could not be resolved ({type(exc).__name__})"
            )
            return bound

    bound = catalog_install_binding_params(name, params)
    if (
        name != "install_marketplace_plugin"
        or str(params.get("source", "")) != "community"
        or "artifactBindingError" not in bound
    ):
        return bound
    try:
        from stitch_backend.domains.plugin_distribution.community import fetch_server_catalog

        server_catalog = await fetch_server_catalog()
        server_bound = catalog_install_binding_params(name, params, catalog=server_catalog)
        if "artifactBindingError" not in server_bound:
            server_bound["catalogChannel"] = "server-approved-community"
            return server_bound
    except Exception:
        logger.debug("server catalog binding resolution failed for %s", name, exc_info=True)
    return bound


async def guard_command(name: str, params: dict[str, Any], caller_role: str | None) -> Assessment:
    """Assess one command. Never raises; ordinary work must not break."""
    try:
        # Artifact execution bindings are produced only after this guard consumes
        # a matching one-shot approval.  They are never caller-controlled input.
        strip_artifact_binding(params)
        cfg = await get_config()
        mode = cfg["mode"]
        if mode == GuardMode.OFF:
            return Assessment(Severity.LOW, (), "guard off", Decision.ALLOW)
        assessment = assess_command(name, params, mode)
        if assessment.decision == Decision.DEFER:
            binding_params = await resolve_catalog_install_binding_params(name, params)
            artifact_digests = _artifact_digests(binding_params)
            if isinstance(binding_params.get("artifactBindingError"), str):
                assessment = replace(
                    assessment,
                    decision=Decision.BLOCK,
                    reason=(
                        f"{assessment.reason}; cannot bind artifact identity: "
                        f"{binding_params['artifactBindingError']}"
                    ),
                )
                if _severity_rank(assessment.severity.value) >= _severity_rank(str(cfg["minSeverity"])):
                    await record_event(name, params, caller_role, assessment, mode)
                return assessment
            resolved_remote_ref = artifact_digests.get("remoteArtifact.urlRef")
            if (
                name in {"install_plugin_from_source", "install_community_plugin", "install_marketplace_plugin"}
                and isinstance(resolved_remote_ref, str)
                and len(resolved_remote_ref) == 40
                and all(ch in "0123456789abcdef" for ch in resolved_remote_ref.lower())
            ):
                # Bind execution to the exact commit that was approved rather
                # than cloning the mutable branch/tag again after approval.
                # The dispatcher passes this same params object to the command,
                # so rewriting here closes the approval-to-clone race.  Catalog
                # installs do not accept ``ref`` as a caller input; carry the
                # approved resolution explicitly so their execution layer can
                # checkout + verify that commit instead of trusting a fresh
                # catalog/ref lookup.
                binding_params["ref"] = resolved_remote_ref
                if name == "install_plugin_from_source":
                    params["ref"] = resolved_remote_ref
                else:
                    binding_params["approvedCommitSha"] = resolved_remote_ref
                    params["approvedCommitSha"] = resolved_remote_ref
                artifact_digests = _artifact_digests(binding_params)
            for binding_key in (
                "catalogPath",
                "catalogSha256",
                "officialVersion",
                "officialPackageUrl",
                "officialPackageSha256",
                "officialPackageSignature",
                "officialArtifactPlatform",
                "officialArtifactVariantIndex",
            ):
                if binding_key in binding_params:
                    # Keep the artifact identity with the command invocation.
                    # Execution validates it against the catalog/manifest entry it uses,
                    # then works from the copied values rather than re-reading
                    # mutable feed fields after the guard decision.
                    params[binding_key] = binding_params[binding_key]
            if binding_params.get("catalogSourceKind") == "release":
                # Execution aliases for the already fingerprinted release identity.
                # Include them in the fingerprint as deterministic aliases as well:
                # the first guard call copies them into ``params``, so a retry would
                # otherwise carry caller-visible keys that were absent on queueing.
                binding_params["catalogReleaseUrl"] = binding_params.get("url")
                binding_params["catalogReleaseSha256"] = binding_params.get("expected_sha256")
                params["catalogReleaseUrl"] = binding_params["catalogReleaseUrl"]
                params["catalogReleaseSha256"] = binding_params["catalogReleaseSha256"]
            fingerprint = action_fingerprint(
                name,
                binding_params,
                caller_role,
                artifact_digests=artifact_digests,
            )
            if artifact_digests.get("remoteArtifact.urlRef") == "unresolved":
                # A mutable remote ref that cannot be resolved is not an
                # artifact-bound action.  If it were queued normally, the
                # stable unresolved marker would make the approval reusable
                # even after the ref moved or the transport became unsafe.
                assessment = replace(
                    assessment,
                    decision=Decision.BLOCK,
                    reason=f"{assessment.reason}; cannot bind mutable remote artifact ref",
                )
                if _severity_rank(assessment.severity.value) >= _severity_rank(str(cfg["minSeverity"])):
                    await record_event(name, params, caller_role, assessment, mode)
                return assessment
            if any(
                isinstance(value, str) and value.startswith("unbound:incomplete-python-dependency-closure")
                for value in artifact_digests.values()
            ):
                # A capped static import walk is not evidence that the remaining
                # bytes are benign.  Never queue such a partial closure as an
                # approvable artifact binding.
                assessment = replace(
                    assessment,
                    decision=Decision.BLOCK,
                    reason=f"{assessment.reason}; cannot bind complete python dependency closure",
                )
                if _severity_rank(assessment.severity.value) >= _severity_rank(str(cfg["minSeverity"])):
                    await record_event(name, params, caller_role, assessment, mode)
                return assessment
            rejection = active_rejection(fingerprint)
            if rejection is not None:
                assessment = replace(
                    assessment,
                    decision=Decision.BLOCK,
                    reason=f"{assessment.reason}; exact action rejected by operator",
                )
            elif consume_approved(fingerprint):
                try:
                    from stitch_backend.domains.security_audit.journal import record_audit_event

                    _uid = params.get("_caller_user_id")
                    record_audit_event(
                        "approval.consumed",
                        actor_role=caller_role,
                        actor_user_id=_uid if isinstance(_uid, int) else None,
                        actor_username=params.get("_caller_username") if isinstance(params.get("_caller_username"), str) else None,
                        command=name,
                        decision="allow",
                        outcome="consumed",
                        target=fingerprint,
                        provenance={"source": "security_guard"},
                        detail={"severity": assessment.severity.value},
                    )
                except Exception:
                    logger.debug("security audit recording skipped for approval consumption", exc_info=True)
                # The digest manifest was measured before consumption and is the
                # byte identity that made this retry exactly match the approved
                # fingerprint.  Carry it into the handler so execution re-checks
                # those bytes instead of trusting the mutable path again.
                attach_artifact_binding(
                    params,
                    command=name,
                    fingerprint=fingerprint,
                    artifact_digests=artifact_digests,
                )
                assessment = replace(
                    assessment,
                    decision=Decision.ALLOW,
                    reason=f"{assessment.reason}; exact action approved by operator for one retry",
                )
            elif pending_rate_exceeded(caller_role, params.get("_caller_user_id")):
                assessment = replace(
                    assessment,
                    decision=Decision.BLOCK,
                    reason=f"{assessment.reason}; approval inbox rate limit exceeded for caller",
                )
            else:
                resolved_keys = (
                    "id",
                    "version",
                    "source",
                    "catalogChannel",
                    "catalogSourceKind",
                    "catalogPath",
                    "catalogSha256",
                    "approvedCommitSha",
                    "officialVersion",
                    "officialPackageUrl",
                    "officialPackageSha256",
                    "officialPackageSignature",
                    "officialArtifactPlatform",
                    "officialArtifactVariantIndex",
                    "url",
                    "ref",
                    "release",
                    "expected_sha256",
                )
                review_extra = {
                    "resolvedInputs": {
                        key: binding_params[key]
                        for key in resolved_keys
                        if key in binding_params
                    },
                    # Digests/ref resolutions are safe review metadata: they bind
                    # bytes/commits without storing artifact contents or secrets.
                    "artifactDigests": artifact_digests,
                }
                # Queue the enriched copy so the stored approval fingerprint is
                # the same artifact-bound fingerprint later consumed on retry.
                # The review projection additionally labels which inputs were
                # resolved server-side instead of supplied verbatim by the caller.
                pending = queue_pending(
                    name,
                    binding_params,
                    caller_role,
                    assessment,
                    review_extra=review_extra,
                    artifact_digests=artifact_digests,
                )
                assessment = replace(assessment, approval_id=str(pending["id"]))
                try:
                    from stitch_backend.domains.security_audit.journal import record_audit_event

                    _uid = params.get("_caller_user_id")
                    record_audit_event(
                        "approval.requested",
                        actor_role=caller_role,
                        actor_user_id=_uid if isinstance(_uid, int) else None,
                        actor_username=params.get("_caller_username") if isinstance(params.get("_caller_username"), str) else None,
                        command=name,
                        decision="defer",
                        outcome="pending",
                        target=str(pending["id"]),
                        provenance={"source": "security_guard"},
                        detail={"severity": assessment.severity.value, "reason": assessment.reason},
                    )
                except Exception:
                    logger.debug("security audit recording skipped for approval request", exc_info=True)
                await event_bus.emit(
                    "security.guard.approval_requested",
                    approval_broadcast_view(pending),
                )
        if _severity_rank(assessment.severity.value) >= _severity_rank(str(cfg["minSeverity"])):
            await record_event(name, params, caller_role, assessment, mode)
        return assessment
    except Exception:
        logger.exception("security guard failed for command %s", name)
        policy_name = _canonical_policy_command_name(name)
        try:
            from stitch_backend.core.command_registry import get_command_meta

            meta = get_command_meta(policy_name)
            sensitive = (
                bool(meta.risk_categories)
                or meta.admin_only
                or not meta.readonly
                or policy_name in _CONTROL_PLANE_COMMANDS
                or policy_name in _SECRET_ACCESS_COMMANDS
                or policy_name in _SENSITIVE_FALLBACK_COMMANDS
            )
        except Exception:
            sensitive = (
                policy_name in _SENSITIVE_FALLBACK_COMMANDS
                or policy_name in _CONTROL_PLANE_COMMANDS
                or policy_name in _SECRET_ACCESS_COMMANDS
                or policy_name.startswith(("plugin.", "security_guard_"))
            )
        if sensitive:
            return Assessment(
                Severity.HIGH,
                ("guard_error",),
                "security guard error; sensitive action denied fail-closed",
                Decision.BLOCK,
            )
        return Assessment(Severity.LOW, (), "guard error", Decision.ALLOW)


def list_events(limit: int = 100) -> list[dict[str, Any]]:
    return _read_events(max(1, min(limit, 500)))


def clear_events() -> None:
    path = _events_path()
    if path.exists():
        path.unlink()


def list_approvals(limit: int = 100) -> list[dict[str, Any]]:
    return list_pending(limit)


def approve_action(approval_id: str) -> dict[str, Any] | None:
    return approve_pending(approval_id)


def reject_action(approval_id: str) -> dict[str, Any] | None:
    return reject_pending(approval_id)


def get_continuation(continuation_id: str) -> dict[str, Any] | None:
    return continuation_status(continuation_id)
