"""Sticky-session `{sid}` helpers for proxy usernames.

Kept in proxy_library (Zone-1) so egress resolution can materialize
usernames without importing the closed registration domain.
"""

from __future__ import annotations

import secrets

SID_PLACEHOLDER = "{sid}"


def has_sid_placeholder(username: str | None) -> bool:
    return username is not None and SID_PLACEHOLDER in username


def new_sid() -> str:
    return secrets.token_hex(6)


def materialize_username(username: str, sid: str) -> str:
    return username.replace(SID_PLACEHOLDER, sid)
