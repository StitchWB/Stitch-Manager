"""Account Status service — status checks + profile session management.

Ported from Rust ``commands/account/active.rs``.
- ``check_account_status`` dispatches to provider-specific quota checkers.
- ``check_windsurf_balance`` calls the Windsurf API directly.
- Profile session commands manage tags + browser session data.
"""

from __future__ import annotations

import inspect
import json
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import text

from autoreg.provider_ids import ProviderId
from stitch_backend.core.exceptions import AccountNotFoundError

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_HTTP_TIMEOUT = 15.0


def _now_rfc3339() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _now_sqlite() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _is_token_expired(expires_at: str | datetime | None) -> bool:
    if not expires_at:
        return True
    try:
        if isinstance(expires_at, datetime):
            exp = expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
        else:
            exp = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
        return datetime.now(UTC) >= exp
    except (ValueError, TypeError):
        return True


def _wire_datetime(value: str | datetime | None) -> str | None:
    """Return a JSON-safe timestamp while preserving legacy string shapes."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()
    return str(value)


def _parse_status_datetime(value: Any) -> datetime | None:
    """Parse epoch seconds or an ISO timestamp used by provider status hooks."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=UTC)
    if isinstance(value, str):
        try:
            if value.strip().replace(".", "", 1).isdigit():
                return datetime.fromtimestamp(float(value), tz=UTC)
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
        except (ValueError, OverflowError, OSError):
            return None
    return None


def _status_info(
    provider: str, email: str, is_active: bool, plan: str,
    quota_used: int = 0, quota_limit: int = -1,
    expires_at: str | None = None, raw: str | None = None,
) -> dict[str, Any]:
    pct = (quota_used / quota_limit * 100) if quota_limit > 0 else 0.0
    return {
        "provider": provider,
        "email": email,
        "isActive": is_active,
        "plan": plan,
        "quotaUsed": quota_used,
        "quotaLimit": quota_limit,
        "quotaPercent": pct,
        "flowCreditsUsed": None,
        "flowCreditsLimit": None,
        "expiresAt": _wire_datetime(expires_at),
        "resetsAt": None,
        "rawResponse": raw,
    }


# ── check_account_status ─────────────────────────────────────────────────────

# Provider-plugin status hook contract (implemented optionally as
# ``ProviderClass.check_account_status(account)``):
#
#   async-or-sync checker(account: dict) -> {
#       "is_active": bool,
#       "plan": str,
#       "quota_used": number,
#       "quota_limit": number,
#       "account_status": "active" | "limit_hit" | "expired" | "banned" | ...,
#       "resets_at": epoch-seconds | ISO-string | datetime | None,
#       "cooldown_until": epoch-seconds | ISO-string | datetime | None,
#       "raw": str | None,
#       "persist": bool,          # false for transient network/API failures
#   }
#
# The hook is deliberately data-only and provider-neutral: open-core owns the
# dispatch/persistence shape, while provider plugins own their private wire
# protocol.  CamelCase aliases are accepted for resilience, but new plugins
# should emit the snake_case contract above.


def _plugin_result_value(result: dict[str, Any], snake: str, camel: str, default: Any = None) -> Any:
    value = result.get(snake, result.get(camel, default))
    return default if value is None else value


async def _provider_plugin_status(
    db: AsyncSession,
    account: dict[str, Any],
    account_id: int | str,
    *,
    proxy_url: str | None = None,
) -> dict[str, Any] | None:
    """Run a provider-plugin status checker when one is installed."""
    provider = str(account.get("provider") or "")
    if not provider:
        return None
    try:
        from stitch_backend.core.command_registry import scan_providers

        provider_cls = scan_providers().get(provider)
    except Exception as exc:  # noqa: BLE001 — open-core builds have no provider tree
        logger.debug("provider status hook lookup failed for %s: %s", provider, exc)
        return None
    if provider_cls is None:
        return None
    checker = getattr(provider_cls, "check_account_status", None)
    if not callable(checker):
        return None

    if proxy_url:
        # Hooks receive a data-only context; the private key names the
        # server-resolved egress URL without changing the persisted contract.
        # Plugins fall back to their historical global proxy when it is absent.
        account = dict(account)
        account["_egress_proxy_url"] = proxy_url

    result = checker(account)
    if inspect.isawaitable(result):
        result = await result
    if not isinstance(result, dict):
        raise RuntimeError(
            f"provider {provider!r} status hook returned {type(result).__name__}, expected dict"
        )

    email = str(account.get("email") or "")
    expires_at = account.get("expires_at")
    is_active = bool(_plugin_result_value(result, "is_active", "isActive", False))
    quota_used = _safe_int(_plugin_result_value(result, "quota_used", "quotaUsed", 0))
    quota_limit = _safe_int(_plugin_result_value(result, "quota_limit", "quotaLimit", -1), -1)
    raw = _plugin_result_value(result, "raw", "rawResponse", result.get("error"))
    resets_dt = _parse_status_datetime(
        _plugin_result_value(result, "resets_at", "resetsAt")
    )
    cooldown_dt = _parse_status_datetime(
        _plugin_result_value(result, "cooldown_until", "cooldownUntil")
    )

    status = _status_info(
        provider,
        email,
        is_active,
        str(result.get("plan") or "Unknown"),
        quota_used=quota_used,
        quota_limit=quota_limit,
        expires_at=expires_at,
        raw=str(raw) if raw is not None else None,
    )
    if resets_dt is not None:
        status["resetsAt"] = _wire_datetime(resets_dt)
    if cooldown_dt is not None:
        status["cooldownUntil"] = _wire_datetime(cooldown_dt)
    else:
        status["cooldownUntil"] = None

    if bool(result.get("persist", True)):
        account_status = str(result.get("account_status") or "")
        if not account_status:
            if cooldown_dt is not None and cooldown_dt > datetime.now(UTC):
                account_status = "limit_hit"
            elif is_active:
                account_status = "active"
            else:
                account_status = "expired"
        await _update_account_status(
            db,
            account_id,
            account_status,
            quota_used=quota_used,
            quota_limit=quota_limit,
            cooldown_until=cooldown_dt,
        )
    return status


async def check_account_status(db: AsyncSession, account_id: int | str) -> dict[str, Any]:
    """Check account status — dispatches to provider-specific handlers."""
    account = await _get_account(db, account_id)
    if not account:
        raise AccountNotFoundError(account_id)

    provider = account.get("provider", "")
    email = account.get("email", "")
    token = account.get("token")
    expires_at = account.get("expires_at")

    from stitch_backend.domains.proxy_library.account_egress import (
        resolve_account_proxy_url,
    )

    account_proxy_url = await resolve_account_proxy_url(db, account)

    # Installed provider plugins get first dispatch.  In particular this lets
    # token-less-expiry providers (session JWTs without a mirrored expires_at
    # column) validate the credential live instead of being rejected by the
    # legacy generic expiry gate below.
    plugin_status = await _provider_plugin_status(
        db, account, account_id, proxy_url=account_proxy_url
    )
    if plugin_status is not None:
        return plugin_status

    # Token expired?
    if _is_token_expired(expires_at):
        # Expected business state (surfaced in the UI payload), not an
        # anomaly — keep it out of the WARNING/stderr stream.
        logger.debug("Token for account %d (%s) is expired", account_id, email)
        return _status_info(
            provider, email, False, "Expired",
            expires_at=expires_at,
            raw="Token expired. Please re-authenticate.",
        )

    # Provider dispatch — use ProviderId enum for exhaustive, typo-proof matching
    _pid = provider  # keep original string for _status_info calls

    if provider in (ProviderId.AWS.value, ProviderId.AWS_BUILDER_ID.value):
        return _status_info(
            _pid, email, account.get("status") == "active",
            "AWS Builder ID", expires_at=expires_at,
            raw="AWS Builder ID account - used for OAuth authorization",
        )

    if provider == ProviderId.GITHUB.value:
        is_active = bool(token) and not _is_token_expired(expires_at)
        return _status_info(
            _pid, email, is_active, "GitHub Account",
            expires_at=expires_at,
            raw="GitHub account - used for OAuth authorization",
        )

    if provider == ProviderId.TRAE.value:
        is_active = bool(token) and not _is_token_expired(expires_at)
        return _status_info(
            _pid, email, is_active, "Trae Account",
            expires_at=expires_at,
            raw="Trae quota check not yet implemented",
        )

    if provider == ProviderId.WINDSURF.value:
        if not token:
            raise RuntimeError("No token found for Windsurf account")
        metadata = account.get("metadata")
        installation_id = "unknown"
        if metadata:
            try:
                meta_json = json.loads(metadata)
                installation_id = meta_json.get("installationId", "unknown")
            except (json.JSONDecodeError, TypeError):
                pass
        status = await _check_windsurf_quota(
            token, installation_id, proxy_url=account_proxy_url
        )
        # Update DB
        status_str = "active" if status["isActive"] else "expired"
        if "Banned" in status.get("plan", ""):
            status_str = "banned"
        await _update_account_status(
            db, account_id, status_str,
            quota_used=status.get("quotaUsed", 0),
            quota_limit=status.get("quotaLimit", 0),
        )
        return status

    if provider in (ProviderId.KIRO.value, ProviderId.KIRO_V2.value):
        if not token:
            raise RuntimeError("No token found for Kiro account")
        # Kiro quota check via CodeWhisperer API
        quota = await _check_kiro_quota(token, proxy_url=account_proxy_url)
        if quota.get("error"):
            return _status_info(
                _pid, email, False, "Error",
                expires_at=expires_at, raw=quota["error"],
            )
        used = quota.get("used", 0)
        limit = quota.get("limit", 0)
        await _update_account_status(
            db, account_id, "active", used, quota_limit=limit,
        )
        return _status_info(
            _pid, email, True, "Pro",
            quota_used=used, quota_limit=limit,
            expires_at=expires_at,
        )

    raise RuntimeError(f"Status check not supported for provider: {provider!r}")


# ── check_windsurf_balance ────────────────────────────────────────────────────

async def check_windsurf_balance(api_key: str) -> dict[str, Any]:
    """Check Windsurf account balance using API key."""
    if not api_key.strip():
        raise ValueError("API key is required")
    import uuid
    installation_id = str(uuid.uuid4())
    return await _check_windsurf_quota(api_key, installation_id)


# ── Profile session commands ──────────────────────────────────────────────────

async def open_account_profile_session(db: AsyncSession, account_id: int | str) -> None:
    """Open a manual profile session for an account."""
    account = await _get_account(db, account_id)
    if not account:
        raise RuntimeError(f"Account {account_id} not found")

    tags = _parse_tags(account.get("tags"))
    _tag_add_unique(tags, "profile:manual")
    _tag_add_unique(tags, "profile:pending")
    tags[:] = [t for t in tags if t != "profile:ready"]
    await _update_account_tags(db, account_id, tags)

    # Save basic session data
    now = _now_rfc3339()
    session_data = json.dumps({
        "profileProvider": "persistent-browser",
        "state": "login_in_progress",
        "openedAt": now,
        "accountId": account_id,
        "provider": account.get("provider", ""),
    })
    await _save_browser_session(db, account_id, "", "{}", session_data)
    logger.info("Profile session opened for account %d", account_id)


async def confirm_account_profile_session(db: AsyncSession, account_id: int | str) -> None:
    """Confirm manual login for a profile session."""
    account = await _get_account(db, account_id)
    if not account:
        raise RuntimeError(f"Account {account_id} not found")

    tags = _parse_tags(account.get("tags"))
    _tag_add_unique(tags, "profile:manual")
    tags[:] = [t for t in tags if t != "profile:pending"]
    _tag_add_unique(tags, "profile:ready")
    await _update_account_tags(db, account_id, tags)

    # Update session state
    now = _now_rfc3339()
    session_raw = account.get("session_data") or "{}"
    try:
        session_json = json.loads(session_raw)
    except (json.JSONDecodeError, TypeError):
        session_json = {}
    session_json["state"] = "ready"
    session_json["lastLoginAt"] = now
    session_data = json.dumps(session_json)

    profile_path = account.get("profile_path", "")
    cookies = account.get("cookies", "{}")
    await _save_browser_session(db, account_id, profile_path, cookies, session_data)

    # Increment login_count and set last_login_at
    now_sql = _now_sqlite()
    await db.execute(
        text(
            "UPDATE accounts SET login_count = login_count + 1, "
            "last_login_at = :now, updated_at = :now WHERE id = :id"
        ),
        {"now": now_sql, "id": account_id},
    )
    await db.flush()
    logger.info("Profile session confirmed for account %d", account_id)


async def clear_account_profile_session(db: AsyncSession, account_id: int | str) -> None:
    """Clear profile session data and tags for an account."""
    account = await _get_account(db, account_id)
    if not account:
        raise RuntimeError(f"Account {account_id} not found")

    tags = _parse_tags(account.get("tags"))
    tags[:] = [t for t in tags if not t.startswith("profile:")]
    await _update_account_tags(db, account_id, tags)

    now = _now_sqlite()
    await db.execute(
        text("UPDATE accounts SET profile_path='', cookies='', session_data='', updated_at=:now WHERE id=:id"),
        {"now": now, "id": account_id},
    )
    await db.flush()
    logger.info("Profile session cleared for account %d", account_id)


# ── Internal helpers ──────────────────────────────────────────────────────────

def _decrypt_stored_secret(value: Any) -> Any:
    """Best-effort decode for EncryptedText values read through raw SQL.

    ``SELECT *`` bypasses SQLAlchemy column type deserialization, so Fernet
    ciphertext otherwise reaches outbound bearer-token checks verbatim.
    Legacy plaintext and undecryptable values pass through unchanged.
    """
    if not isinstance(value, str) or not value.startswith("gAAAAA"):
        return value
    try:
        from stitch_backend.security.fernet_at_rest import decrypt

        return decrypt(value)
    except Exception:  # noqa: BLE001 — legacy plaintext/wrong-key fallback
        return value


async def _get_account(db: AsyncSession, account_id: int | str) -> dict[str, Any] | None:
    result = await db.execute(
        text("SELECT * FROM accounts WHERE id = :id"), {"id": account_id},
    )
    row = result.fetchone()
    if not row:
        return None
    account = dict(row._mapping)
    for key in ("token", "refresh_token", "api_key", "password"):
        account[key] = _decrypt_stored_secret(account.get(key))
    return account


_COOLDOWN_UNSET = object()


async def _update_account_status(
    db: AsyncSession, account_id: int | str, status: str, quota_used: int = 0,
    quota_limit: int = 0, cooldown_until: datetime | None | object = _COOLDOWN_UNSET,
) -> None:
    now = _now_sqlite()
    sql = (
        "UPDATE accounts SET status=:s, quota_used=:q, quota_limit=:ql, "
        "quota_checked_at=:now, last_checked_at=:now, updated_at=:now"
    )
    params: dict[str, Any] = {
        "s": status, "q": quota_used, "ql": quota_limit, "now": now, "id": account_id,
    }
    if cooldown_until is not _COOLDOWN_UNSET:
        sql += ", cooldown_until=:cooldown_until"
        params["cooldown_until"] = (
            cooldown_until.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
            if isinstance(cooldown_until, datetime)
            else None
        )
    sql += " WHERE id=:id"
    await db.execute(text(sql), params)
    await db.flush()


async def _update_account_tags(db: AsyncSession, account_id: int | str, tags: list[str]) -> None:
    now = _now_sqlite()
    await db.execute(
        text("UPDATE accounts SET tags=:tags, updated_at=:now WHERE id=:id"),
        {"tags": json.dumps(tags), "now": now, "id": account_id},
    )
    await db.flush()


async def _save_browser_session(
    db: AsyncSession, account_id: int | str, profile_path: str, cookies: str, session_data: str,
) -> None:
    now = _now_sqlite()
    await db.execute(
        text(
            "UPDATE accounts SET profile_path=:pp, cookies=:c, "
            "session_data=:sd, updated_at=:now WHERE id=:id"
        ),
        {"pp": profile_path, "c": cookies, "sd": session_data, "now": now, "id": account_id},
    )
    await db.flush()


def _parse_tags(tags_raw: str | None) -> list[str]:
    if not tags_raw or not tags_raw.strip():
        return []
    try:
        parsed = json.loads(tags_raw)
        if isinstance(parsed, list):
            return [str(t) for t in parsed if isinstance(t, str)]
    except (json.JSONDecodeError, TypeError):
        pass
    return []


def _tag_add_unique(tags: list[str], tag: str) -> None:
    if tag not in tags:
        tags.append(tag)


# ── External API calls ────────────────────────────────────────────────────────

def _safe_int(val: Any, default: int = 0) -> int:
    """Safely convert a value to int, matching Rust's `.unwrap_or(0)`."""
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


async def _check_windsurf_quota(
    api_key: str, installation_id: str, *, proxy_url: str | None = None
) -> dict[str, Any]:
    """Check Windsurf (Codeium) quota via GetUserStatus gRPC-web endpoint.

    Matches Rust ``account_status_service.rs`` → ``check_windsurf_status``.
    """
    url = (
        "https://server.codeium.com"
        "/exa.seat_management_pb.SeatManagementService/GetUserStatus"
    )
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    body = {"metadata": {"installationId": installation_id}}

    try:
        from stitch_backend.domains.kiro_proxy.server import _get_outbound_proxy
        proxy_url = proxy_url or _get_outbound_proxy()
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT, proxy=proxy_url) as client:
            resp = await client.post(url, json=body, headers=headers)
            if resp.status_code >= 400:
                return _status_info(
                    "windsurf", "", False, "Error",
                    raw=f"Codeium API returned {resp.status_code}",
                )
            data = resp.json()
    except httpx.TimeoutException:
        return _status_info("windsurf", "", False, "Error", raw="Codeium API timeout")
    except Exception as exc:
        return _status_info("windsurf", "", False, "Error", raw=str(exc))

    # Parse nested Codeium response: userStatus / planStatus
    user_status = data.get("userStatus", data)
    plan_status = data.get("planStatus", data)

    email = user_status.get("email", "")
    is_active = user_status.get("isActive", False)
    used = _safe_int(plan_status.get("usedPromptCredits", plan_status.get("usage", 0)))
    limit = _safe_int(plan_status.get("availablePromptCredits", plan_status.get("limit", 500)))
    banned = user_status.get("banned", False) or user_status.get("suspended", False)

    plan = "Pro" if is_active else "Free"
    if banned:
        plan = "Banned"
        is_active = False

    return _status_info(
        "windsurf", email, is_active, plan,
        quota_used=used, quota_limit=limit,
        raw=json.dumps(data, ensure_ascii=False)[:500],
    )


async def _check_kiro_quota(token: str, *, proxy_url: str | None = None) -> dict[str, Any]:
    """Check Kiro quota via CodeWhisperer API."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    try:
        from stitch_backend.domains.kiro_proxy.server import _get_outbound_proxy
        proxy_url = proxy_url or _get_outbound_proxy()
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT, proxy=proxy_url) as client:
            resp = await client.get(
                "https://api.us-east-1.codewhisperer.amazonaws.com/quota",
                headers=headers,
            )
            if resp.status_code == 403:
                return {"error": "BANNED - Account suspended (403)"}
            if resp.status_code == 401:
                return {"error": "UNAUTHORIZED - Token expired"}
            if resp.status_code >= 400:
                return {"error": f"CodeWhisperer API returned {resp.status_code}"}
            data = resp.json()
    except httpx.TimeoutException:
        return {"error": "CodeWhisperer API timeout"}
    except Exception as exc:
        return {"error": str(exc)}

    used = _safe_int(data.get("used", 0))
    limit = _safe_int(data.get("limit", data.get("totalQuota", 0)))
    return {"used": used, "limit": limit}
