"""Per-account egress proxy resolution.

Registration persists the drawn library entry on the account as::

    proxy_config = {
        "proxy_library_id": "<proxy_library_entries.id>",
        "sid": "<sticky-session id>",          # only for {sid} templates
        "username": "<materialized username>", # snapshot from registration
    }

The password never lands on the account row.  Resolution therefore reads the
current library entry, reuses the account's materialized sticky username (or
substitutes the stored sid into the entry template), and combines it with the
entry's current password.  Accounts without ``proxy_config`` resolve to None —
their callers keep the pre-existing direct/global-proxy behaviour.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from stitch_backend.domains.accounts.models import Account
from stitch_backend.domains.proxy_library.models import ProxyLibraryEntry
from stitch_backend.domains.proxy_library.service import _load_secret, _trim_to_opt
from stitch_backend.domains.proxy_library.sid import (
    has_sid_placeholder,
    materialize_username,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AccountProxyResolution:
    """Ready-to-use egress proxy plus non-secret provenance."""

    url: str = field(repr=False)
    account_id: str | None = None
    entry_id: str = ""
    sid: str | None = None


def parse_account_proxy_config(raw: Any) -> dict[str, Any]:
    """Normalize the JSON ``proxy_config`` column to a dict.

    ORM reads already yield a dict; raw ``SELECT *`` status-check reads can
    yield the underlying JSON text depending on the driver.
    """
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def _field(account: Any, name: str) -> Any:
    if isinstance(account, dict):
        return account.get(name)
    return getattr(account, name, None)


def proxy_entry_id_for_account(account: Any) -> str | None:
    """Return the library entry pinned by the account's proxy_config, if any."""
    config = parse_account_proxy_config(_field(account, "proxy_config"))
    entry_id = _trim_to_opt(
        config.get("proxy_library_id") or config.get("proxyLibraryId")
    )
    return str(entry_id) if entry_id else None


def _materialized_username(
    config: dict[str, Any], entry: ProxyLibraryEntry
) -> str | None:
    sid = _trim_to_opt(config.get("sid"))
    configured = _trim_to_opt(
        config.get("username") or config.get("proxy_username")
    )
    if configured:
        if sid and has_sid_placeholder(configured):
            return materialize_username(configured, sid)
        return configured

    entry_username = (
        _load_secret(entry.username) if entry.username else None
    )
    entry_username = _trim_to_opt(entry_username)
    if entry_username and sid and has_sid_placeholder(entry_username):
        return materialize_username(entry_username, sid)
    return entry_username


def build_account_proxy_url(
    entry: ProxyLibraryEntry, config: dict[str, Any]
) -> str | None:
    """Build the consumable proxy URL for one account config + library entry."""
    if not entry.enabled:
        return None
    username = _materialized_username(config, entry)
    password = _load_secret(entry.password) if entry.password else None
    auth = ""
    if username:
        auth = quote(str(username), safe="")
        if password:
            auth += f":{quote(str(password), safe='')}"
        auth += "@"
    return f"{entry.proxy_type}://{auth}{entry.host}:{entry.port}"


async def resolve_account_proxy(
    session: Any, account: Any
) -> AccountProxyResolution | None:
    """Resolve an account ORM row/dict to its per-account egress proxy.

    Returns None when the account has no persisted ``proxy_config`` entry,
    when the referenced library row is gone/disabled, or when resolution
    fails.  Failure is deliberately non-fatal: proxy consumption must never
    make an account unusable relative to the pre-proxy-consumption behaviour.
    """
    account_id = _trim_to_opt(_field(account, "id"))
    entry_id = proxy_entry_id_for_account(account)
    if not entry_id:
        return None
    config = parse_account_proxy_config(_field(account, "proxy_config"))

    try:
        entry = await session.get(ProxyLibraryEntry, entry_id)
        if entry is None:
            logger.debug(
                "account proxy resolution: entry %s for account %s no longer exists",
                entry_id,
                account_id,
            )
            return None
        url = build_account_proxy_url(entry, config)
        if not url:
            return None
        return AccountProxyResolution(
            url=url,
            account_id=str(account_id) if account_id else None,
            entry_id=entry_id,
            sid=_trim_to_opt(config.get("sid")),
        )
    except Exception as exc:  # noqa: BLE001 — consumption is best-effort
        logger.warning(
            "account proxy resolution failed for account %s entry %s: %s",
            account_id,
            entry_id,
            exc,
        )
        return None


async def resolve_account_proxy_url(session: Any, account: Any) -> str | None:
    """Convenience wrapper returning only the ready-to-use proxy URL."""
    resolved = await resolve_account_proxy(session, account)
    return resolved.url if resolved is not None else None


async def resolve_account_proxy_url_by_id(
    session: Any, account_id: str | int
) -> str | None:
    """Load an account by primary key and resolve its egress proxy URL."""
    try:
        account = await session.get(Account, str(account_id))
    except Exception as exc:  # noqa: BLE001 — consumption is best-effort
        logger.warning(
            "account proxy resolution failed to load account %s: %s",
            account_id,
            exc,
        )
        return None
    if account is None:
        return None
    return await resolve_account_proxy_url(session, account)
