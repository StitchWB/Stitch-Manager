"""Caller-identity forwarding helpers for plugin command routers.

HTTP request bodies are caller-controlled.  Plugins nevertheless need a
trustworthy caller identity for owner-scoped rows, so routers must rebuild
that part of the parameter dictionary exclusively from dispatcher-injected
``_caller_user_id`` / ``_caller_role`` values.  In particular, the unprefixed
``owner_id`` spelling used by host-internal SPI proxies must never be accepted
from a client body as an identity hint.
"""

from __future__ import annotations

from typing import Any

#: Unprefixed spellings plugins use as identity inputs.  They are legitimate
#: only when constructed by trusted host-side code (for example SPI proxies);
#: client-supplied copies are stripped at every user-dispatchable router.
CALLER_IDENTITY_HINT_KEYS = frozenset({
    "owner_id",
    "caller_user_id",
    "caller_role",
})


def plugin_forward_params(
    body: dict[str, Any], *, forward_identity: bool = True
) -> dict[str, Any]:
    """Return parameters safe to forward from a user-facing router.

    Removes dispatcher-internal ``_`` keys and caller-controlled identity
    hints, then optionally re-adds canonical ``caller_user_id`` /
    ``caller_role`` values derived solely from ``_caller_user_id`` and
    ``_caller_role`` injected by the dispatcher.
    """
    params = {
        key: value
        for key, value in body.items()
        if not key.startswith("_") and key not in CALLER_IDENTITY_HINT_KEYS
    }
    if forward_identity:
        params["caller_user_id"] = body.get("_caller_user_id")
        params["caller_role"] = body.get("_caller_role")
    return params


__all__ = ["CALLER_IDENTITY_HINT_KEYS", "plugin_forward_params"]
