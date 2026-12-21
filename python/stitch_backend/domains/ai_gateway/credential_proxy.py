"""Resolve gateway credentials back to their managed account egress proxy.

Autoreg persistence writes one gateway credential for one row in the central
``accounts`` table.  New credentials carry the account id explicitly; rows
created before that linkage existed are matched best-effort by their exact
invocation secret.  Only the account id is cached — the proxy URL itself is
resolved fresh so account/proxy-library edits take effect immediately.
"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy import select

from stitch_backend.domains.accounts.models import Account
from stitch_backend.domains.proxy_library.account_egress import (
    resolve_account_proxy_url_by_id,
)

_LINK_TTL_SECONDS = 300.0
_account_link_cache: dict[str, tuple[str | None, float]] = {}

_METADATA_ACCOUNT_KEYS = (
    "managed_account_id",
    "managedAccountId",
    "account_id",
    "accountId",
)


def reset_credential_proxy_link_cache() -> None:
    """Drop the process-local credential→account linkage cache (tests/control plane)."""
    _account_link_cache.clear()


def _clean_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _metadata_account_id(credential: Any) -> str | None:
    metadata = getattr(credential, "legacy_metadata", None)
    if not isinstance(metadata, dict):
        return None
    for key in _METADATA_ACCOUNT_KEYS:
        account_id = _clean_id(metadata.get(key))
        if account_id:
            return account_id
    return None


async def _existing_account_id(session: Any, account_id: str | None) -> str | None:
    if not account_id:
        return None
    try:
        account = await session.get(Account, account_id)
    except Exception:  # noqa: BLE001 — best-effort linkage only
        return None
    return str(account.id) if account is not None else None


async def _match_account_by_secret(
    session: Any, credential: Any, secret: str
) -> str | None:
    """Best-effort legacy linkage by exact credential secret.

    The autoreg wiring uses ``api_key or token`` as the gateway secret while
    persisting both values on the central account row.  Ambiguous matches are
    refused unless the credential label disambiguates by email — guessing a
    proxy affinity is worse than falling back to direct egress.
    """
    if not secret:
        return None
    try:
        result = await session.execute(
            select(Account).where(Account.proxy_config.is_not(None))
        )
        matches = [
            account
            for account in result.scalars().all()
            if secret in {account.api_key, account.token}
        ]
    except Exception:  # noqa: BLE001 — best-effort linkage only
        return None
    if not matches:
        return None
    if len(matches) == 1:
        return str(matches[0].id)

    label = str(getattr(credential, "label", "") or "").lower()
    if label:
        labelled = [
            account for account in matches
            if str(account.email or "").lower() in label
        ]
        if len(labelled) == 1:
            return str(labelled[0].id)
    return None


async def account_id_for_credential(
    session: Any, credential: Any, secret: str
) -> str | None:
    """Resolve the central account row backing one gateway credential."""
    credential_id = _clean_id(getattr(credential, "id", None))
    now = time.monotonic()
    if credential_id:
        cached = _account_link_cache.get(credential_id)
        if cached is not None and cached[1] > now:
            return cached[0]

    account_id = await _existing_account_id(
        session, _metadata_account_id(credential)
    )
    if account_id is None:
        # ``account_group`` is the upstream-account grouping key; autoreg uses
        # the central account id there.  Arbitrary logical group names are
        # ignored unless they happen to be a real account primary key.
        account_id = await _existing_account_id(
            session, _clean_id(getattr(credential, "account_group", None))
        )
    if account_id is None:
        account_id = await _match_account_by_secret(session, credential, secret)

    if credential_id:
        _account_link_cache[credential_id] = (
            account_id,
            now + _LINK_TTL_SECONDS,
        )
    return account_id


async def resolve_credential_proxy_url(
    session: Any, credential: Any, secret: str
) -> str | None:
    """Resolve the per-account egress proxy URL for one gateway credential."""
    account_id = await account_id_for_credential(session, credential, secret)
    if account_id is None:
        return None
    return await resolve_account_proxy_url_by_id(session, account_id)
