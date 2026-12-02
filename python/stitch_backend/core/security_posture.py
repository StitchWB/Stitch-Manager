"""Machine-readable deployment security posture.

The posture report intentionally contains booleans, counts, enums, stable
warning codes, and non-secret boundary metadata.  It must never include
bootstrap secrets, password hashes, session material, or other secret values.
"""

from __future__ import annotations

import ipaddress
import logging
from typing import Any

from stitch_backend.core.net_boundary import is_loopback_bind_host, parse_ip

logger = logging.getLogger(__name__)

DEPLOYMENT_PROFILE_DESKTOP = "desktop"
DEPLOYMENT_PROFILE_DESKTOP_PROTECTED = "desktop-protected"
DEPLOYMENT_PROFILE_VDS = "vds"
DEPLOYMENT_PROFILES = frozenset({
    DEPLOYMENT_PROFILE_DESKTOP,
    DEPLOYMENT_PROFILE_DESKTOP_PROTECTED,
    DEPLOYMENT_PROFILE_VDS,
})


def normalize_deployment_profile(value: object) -> str:
    """Normalize and validate a deployment profile name."""
    text = str(value or DEPLOYMENT_PROFILE_DESKTOP).strip().lower().replace("_", "-")
    if text not in DEPLOYMENT_PROFILES:
        allowed = ", ".join(sorted(DEPLOYMENT_PROFILES))
        raise ValueError(f"STITCH_DEPLOYMENT_PROFILE must be one of: {allowed}; got {value!r}")
    return text


def deployment_invariant_violations(settings: Any) -> list[str]:
    """Return impossible/weakened combinations for the selected profile.

    ``Settings`` applies the secure floor for unset fields and rejects explicit
    contradictions at load time.  The invariant check still matters for manually
    constructed settings objects and for tests/embedding code that mutates
    settings after creation.
    """
    profile = normalize_deployment_profile(getattr(settings, "deployment_profile", "desktop"))
    violations: list[str] = []
    if profile == DEPLOYMENT_PROFILE_VDS:
        if not bool(getattr(settings, "auth_enabled", True)):
            violations.append("vds profile requires auth_enabled")
        if not bool(getattr(settings, "auth_required", False)):
            violations.append("vds profile requires auth_required")
        if bool(getattr(settings, "desktop_mode", False)):
            violations.append("vds profile forbids desktop_mode")
    elif profile == DEPLOYMENT_PROFILE_DESKTOP_PROTECTED:
        if not bool(getattr(settings, "auth_enabled", True)):
            violations.append("desktop-protected profile requires auth_enabled")
        if not bool(getattr(settings, "auth_required", False)):
            violations.append("desktop-protected profile requires auth_required")
    return violations


def assert_deployment_invariants(settings: Any) -> None:
    """Fail startup when the effective configuration violates its profile."""
    violations = deployment_invariant_violations(settings)
    if violations:
        raise RuntimeError("Invalid deployment security posture: " + "; ".join(violations))


def bind_exposure(host: str | None) -> str:
    """Classify the configured bind host without resolving hostnames."""
    text = str(host or "").strip()
    if not text:
        return "unknown"
    if text in {"*", "0.0.0.0", "::", "[::]"}:
        return "wildcard"
    if is_loopback_bind_host(text):
        return "loopback"
    ip = parse_ip(text)
    if ip is None:
        return "hostname"
    if ip.is_global:
        return "public"
    if ip.is_private:
        return "private"
    return "non-loopback"


def _proxy_trust_report(raw: object) -> dict[str, Any]:
    entries = [part.strip() for part in str(raw or "").split(",") if part.strip()]
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    invalid_count = 0
    for entry in entries:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            invalid_count += 1

    wildcard = any(network.prefixlen == 0 for network in networks)
    if not networks:
        scope = "none"
    elif wildcard:
        scope = "wildcard"
    elif all(network.is_loopback for network in networks):
        scope = "loopback"
    elif all(network.is_private for network in networks):
        scope = "private"
    else:
        scope = "mixed"
    return {
        "configured": bool(networks),
        "cidrCount": len(networks),
        "invalidCount": invalid_count,
        "wildcard": wildcard,
        "scope": scope,
    }


def _desktop_trust_active(*, auth_enabled: bool, auth_required: bool, desktop_mode: bool) -> bool:
    """Whether an unauthenticated loopback client can inherit owner/admin trust."""
    if not auth_enabled:
        return True
    return desktop_mode and not auth_required


def _warning(code: str, severity: str, message: str) -> dict[str, str]:
    return {"code": code, "severity": severity, "message": message}


def _posture_warnings(posture: dict[str, Any], *, runtime: bool) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    profile = posture["profile"]
    exposure = posture["bindExposure"]
    auth_required = bool(posture["authRequired"])

    if exposure != "loopback" and not auth_required:
        severity = "critical" if exposure in {"wildcard", "public"} else "warning"
        warnings.append(_warning(
            "unauthenticated-network-exposure",
            severity,
            "The backend binds a non-loopback address while login is not effectively required.",
        ))

    if posture["desktopMode"] and exposure != "loopback":
        warnings.append(_warning(
            "desktop-mode-network-exposure",
            "warning",
            f"STITCH_DESKTOP_MODE is enabled while the backend binds non-loopback host "
            f"{posture['bindHost']!r}. Remote clients do not inherit machine-owner trust, "
            "but the desktop API surface is network-exposed; prefer a loopback bind or "
            "explicit authentication.",
        ))

    if profile == DEPLOYMENT_PROFILE_DESKTOP:
        if not auth_required:
            warnings.append(_warning(
                "desktop-auth-optional",
                "warning",
                "The desktop profile preserves local convenience: login is not effectively "
                "required for every local API caller.",
            ))
        if posture["desktopTrustActive"]:
            warnings.append(_warning(
                "desktop-local-admin-trust",
                "warning",
                "Unauthenticated genuine-loopback clients can inherit machine-owner/admin "
                "trust; equally privileged local automation remains inside that trust boundary.",
            ))

    if posture["proxyTrust"]["wildcard"]:
        warnings.append(_warning(
            "proxy-trust-wildcard",
            "critical",
            "Trusted proxy configuration contains a wildcard CIDR; forwarded client metadata "
            "is effectively attacker-controlled.",
        ))
    elif profile == DEPLOYMENT_PROFILE_VDS and not posture["proxyTrust"]["configured"]:
        warnings.append(_warning(
            "vds-proxy-trust-missing",
            "warning",
            "The vds profile has no trusted proxy CIDRs; reverse-proxy forwarding metadata "
            "will fail closed and client-aware throttling/audit may degrade.",
        ))
    if posture["proxyTrust"]["invalidCount"]:
        warnings.append(_warning(
            "proxy-trust-invalid",
            "warning",
            "One or more trusted proxy CIDR entries are invalid and are ignored fail-closed.",
        ))

    if runtime:
        if posture["authEnabled"] and not posture["authPolicyAvailable"]:
            warnings.append(_warning(
                "auth-policy-unknown",
                "warning",
                "The effective user/enforce-login policy could not be read; configured "
                "auth-required state is reported instead.",
            ))
        if posture["operatorProofSource"] == "unknown":
            warnings.append(_warning(
                "operator-proof-unknown",
                "warning",
                "Operator proof state could not be read.",
            ))
        if posture["guardMode"] == "unknown":
            warnings.append(_warning(
                "guard-mode-unknown",
                "warning",
                "Security guard mode could not be read.",
            ))
        if profile in {DEPLOYMENT_PROFILE_DESKTOP_PROTECTED, DEPLOYMENT_PROFILE_VDS}:
            if posture["operatorProofSource"] == "none":
                warnings.append(_warning(
                    "operator-proof-missing",
                    "warning",
                    "No account-backed or dedicated operator approval proof is configured.",
                ))
            elif not posture["operatorSecretConfigured"]:
                warnings.append(_warning(
                    "dedicated-operator-secret-missing",
                    "warning",
                    "Operator approvals are backed by an account password rather than a "
                    "dedicated operator secret; the capability split is not active.",
                ))
            if posture["guardMode"] != "alarm":
                warnings.append(_warning(
                    "guard-not-alarm",
                    "warning",
                    "Security guard is not in alarm mode, so high-risk actions are observed "
                    "rather than deferred for operator approval.",
                ))
        if posture["remoteSetupTokenConfigured"] and not posture["authHasUsers"]:
            warnings.append(_warning(
                "remote-setup-token-configured",
                "warning",
                "A remote first-admin setup token is configured; remove it after bootstrap.",
            ))
    return warnings


def build_base_security_posture(settings: Any) -> dict[str, Any]:
    """Build the static part of the posture report (no DB access)."""
    profile = normalize_deployment_profile(getattr(settings, "deployment_profile", "desktop"))
    host = str(getattr(settings, "host", "") or "")
    exposure = bind_exposure(host)
    auth_enabled = bool(getattr(settings, "auth_enabled", True))
    auth_required_configured = bool(getattr(settings, "auth_required", False))
    desktop_mode = bool(getattr(settings, "desktop_mode", False))
    auth_required = auth_required_configured
    proxy_trust = _proxy_trust_report(getattr(settings, "trusted_proxy_cidrs", ""))

    posture: dict[str, Any] = {
        "profile": profile,
        "bindHost": host,
        "bindExposure": exposure,
        "authEnabled": auth_enabled,
        "authRequiredConfigured": auth_required_configured,
        "authRequired": auth_required,
        "authPolicyAvailable": False,
        "authHasUsers": False,
        "authEnforceLogin": True,
        "desktopMode": desktop_mode,
        "desktopTrustActive": _desktop_trust_active(
            auth_enabled=auth_enabled,
            auth_required=auth_required,
            desktop_mode=desktop_mode,
        ),
        "proxyTrust": proxy_trust,
        "proxyTrustConfigured": proxy_trust["configured"],
        "operatorSecretConfigured": False,
        "operatorProofConfigured": False,
        "operatorProofSource": "unknown",
        "guardMode": "unknown",
        "remoteSetupTokenConfigured": bool(getattr(settings, "setup_token", "")),
        "runtimeAvailable": False,
    }
    posture["warnings"] = _posture_warnings(posture, runtime=False)
    return posture


async def _auth_policy_state() -> tuple[int, bool] | None:
    try:
        from stitch_backend.database import run_in_read_session
        from stitch_backend.domains.auth import service as auth_service

        async def _read(session) -> tuple[int, bool]:
            count = await auth_service.count_users(session)
            enforce_login = await auth_service.get_enforce_login(session)
            return count, enforce_login

        return await run_in_read_session(_read)
    except Exception:
        logger.debug("security posture auth-policy probe failed", exc_info=True)
        return None


async def build_security_posture(settings: Any) -> dict[str, Any]:
    """Build the full effective posture report.

    Runtime probes are best-effort: a posture report that cannot reach the DB
    still returns the static security boundary and marks policy data unavailable.
    """
    posture = build_base_security_posture(settings)
    auth_enabled = bool(posture["authEnabled"])
    runtime_available = True

    policy = await _auth_policy_state()
    if policy is None:
        runtime_available = False
    else:
        user_count, enforce_login = policy
        posture["authPolicyAvailable"] = True
        posture["authHasUsers"] = user_count > 0
        posture["authEnforceLogin"] = enforce_login
        if auth_enabled:
            posture["authRequired"] = bool(
                posture["authRequiredConfigured"] or (user_count > 0 and enforce_login)
            )

    posture["desktopTrustActive"] = _desktop_trust_active(
        auth_enabled=auth_enabled,
        auth_required=bool(posture["authRequired"]),
        desktop_mode=bool(posture["desktopMode"]),
    )

    try:
        from stitch_backend.domains.security_guard.commands import (
            _operator_password_hash,
            _operator_proof_configured,
            _operator_proof_source,
        )

        posture["operatorSecretConfigured"] = (await _operator_password_hash()) is not None
        posture["operatorProofConfigured"] = await _operator_proof_configured()
        posture["operatorProofSource"] = await _operator_proof_source()
    except Exception:
        runtime_available = False
        logger.debug("security posture operator-proof probe failed", exc_info=True)

    try:
        from stitch_backend.domains.security_guard.service import get_config

        guard_config = await get_config()
        mode = guard_config.get("mode", "unknown")
        posture["guardMode"] = getattr(mode, "value", mode)
    except Exception:
        runtime_available = False
        logger.debug("security posture guard-mode probe failed", exc_info=True)

    posture["runtimeAvailable"] = runtime_available
    posture["warnings"] = _posture_warnings(posture, runtime=True)
    return posture
