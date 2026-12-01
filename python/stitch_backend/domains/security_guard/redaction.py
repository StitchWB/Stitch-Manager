"""Shared output/log redaction helpers for credential-bearing data.

The security policy module already redacts command parameters.  This module is
for a broader class of observability/API output where credentials can arrive
under provider-specific names or embedded inside serialized JSON strings.
It is intentionally conservative: over-redacting operational output is less
harmful than persisting a live credential.
"""

from __future__ import annotations

import json
import re
from typing import Any

_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}")
_URL_USERINFO_RE = re.compile(r"\b([a-z][a-z0-9+.-]{1,20}://)([^/@\s:]+):([^/@\s]+)@", re.IGNORECASE)
_COOKIE_PAIR_SECRET_RE = re.compile(
    r"(?i)(?<![a-z0-9_])(sid|ssid|hsid|apisid|sapisid|session|sessionid|auth|token)=([^;\s]{8,})"
)
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(?<![a-z0-9_])((?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|passwd|secret|jwt)=)([^&;\s]{4,})"
)

_SECRET_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "cookie",
    "credential",
    "privatekey",
    "session",
    "sso",
    "jwt",
    "bearer",
)
_SECRET_KEY_EXACT = {
    "auth",
    "authorization",
    "apikey",
    "verificationurl",
    "authorizationcode",
    "authcode",
    "devicecode",
    "verificationcode",
    "serviceaccountjson",
    "clientsecret",
    "managementkey",
    "freemodelapikey",
}


def _normalized_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


def is_secret_key(key: Any) -> bool:
    """Heuristic for credential-bearing field names.

    Boolean/numeric metadata often contains secret words (``hasToken``,
    ``tokenRefreshEnabled``, ``passwordLength``).  Those names describe state
    or policy rather than carrying a credential, so they stay visible instead
    of corrupting structured operational data.
    """
    normalized = _normalized_key(key)
    if (
        normalized.startswith((
            "haspassword", "hastoken", "hassecret", "hascookie",
            "hassession", "hascredential", "hasapikey",
        ))
        or normalized.endswith(("enabled", "length", "count"))
    ):
        return False
    return normalized in _SECRET_KEY_EXACT or any(part in normalized for part in _SECRET_KEY_PARTS)


def _is_redactable_secret_value(value: Any) -> bool:
    """True when a secret-named field can plausibly carry a credential.

    Credentials are strings or nested credential containers.  Keeping bools,
    numbers, ``None`` and empty containers intact preserves non-secret state
    shape (``hasToken: false``, ``passwordLength: 12``) while still masking
    real secret material.  Already-masked compatibility placeholders are
    left byte-stable: settings clients use ``********`` as a sentinel meaning
    "existing secret preserved", so replacing it with a different redaction
    label would make a subsequent save overwrite the real secret.
    """
    if isinstance(value, str):
        if value in {"********", "***REDACTED***", "***REDACTED_PRIVATE_KEY***"}:
            return False
        return bool(value)
    if isinstance(value, (dict, list, tuple, set)):
        return bool(value)
    return False


def scrub_secret_text(text: str) -> str:
    """Mask credentials embedded in free text, URLs, cookies and key blocks."""
    value = _PRIVATE_KEY_BLOCK_RE.sub("***REDACTED_PRIVATE_KEY***", text)
    value = _BEARER_RE.sub("Bearer ***REDACTED***", value)
    value = _URL_USERINFO_RE.sub(lambda match: f"{match.group(1)}***REDACTED***@", value)
    value = _COOKIE_PAIR_SECRET_RE.sub(
        lambda match: match.group(0).split("=", 1)[0] + "=***REDACTED***",
        value,
    )
    value = _KEY_VALUE_SECRET_RE.sub(
        lambda match: match.group(1) + "***REDACTED***",
        value,
    )
    return value


def redact_secret_data(value: Any, depth: int = 0, _context_key: str = "") -> Any:
    """Return a redacted copy of nested output data.

    Besides dictionary keys, this understands JSON serialized inside strings —
    a common carrier for provider metadata and registration result payloads.
    """
    if depth > 8:
        return "..."
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        callback_context = "callback" in _context_key or "oauth" in _context_key or "state" in value
        for key, item in value.items():
            normalized = _normalized_key(key)
            oauth_code = normalized == "code" and callback_context
            if (is_secret_key(key) or oauth_code) and _is_redactable_secret_value(item):
                result[key] = "***REDACTED***"
            else:
                result[key] = redact_secret_data(item, depth + 1, normalized)
        return result
    if isinstance(value, (list, tuple)):
        return [redact_secret_data(item, depth + 1, _context_key) for item in value]
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith(("{", "[")) and len(stripped) <= 100_000:
            try:
                embedded = json.loads(stripped)
            except (json.JSONDecodeError, ValueError):
                pass
            else:
                redacted = redact_secret_data(embedded, depth + 1, _context_key)
                return json.dumps(redacted, ensure_ascii=False, separators=(",", ":"))
        return scrub_secret_text(value)
    return value
