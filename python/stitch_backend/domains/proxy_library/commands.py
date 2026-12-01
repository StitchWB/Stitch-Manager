"""Proxy library command handlers.

Exposes CRUD, bulk import, proxy testing, and runtime URL resolution
to the frontend via the command registry.

Per-owner + group-share semantics: reads see own OR instance-shared(NULL)
OR shared into caller's groups; writes filter by the same visible set.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

import logging
from typing import Any

import httpx
from sqlalchemy import and_, delete, or_, select

from stitch_backend.core.command_decorator import command
from stitch_backend.core.command_registry import register_command
from stitch_backend.core.exceptions import StitchError
from stitch_backend.database import run_in_session
from stitch_backend.domains.accounts.models import Account
from stitch_backend.domains.auth.permissions import ensure_permission
from stitch_backend.domains.groups.models import Group
from stitch_backend.domains.groups.service import (
    get_group,
    group_ids_for_user,
    is_member,
)
from stitch_backend.domains.proxy_library.models import (
    ProxyEntryGroupShare,
    ProxyLibraryEntry,
)
from stitch_backend.domains.proxy_library.service import (
    ProxyLibraryDraft,
    ProxyLibraryImportResult,
    _draft_stable_key,
    _keyring_account,
    _keyring_delete,
    _load_secret,
    _now_iso,
    _stable_key,
    _store_secret,
    apply_update,
    draft_to_proxy_url,
    entry_from_draft,
    entry_to_proxy_url,
    import_lines,
    load_proxy_library,
    parse_proxy_line,
)

logger = logging.getLogger(__name__)


def _caller_uid(params: dict) -> int | None:
    """Extract the caller's user ID (None when auth disabled / guest)."""
    return params.get("_caller_user_id")


def _draft_from_dict(d: dict[str, Any]) -> ProxyLibraryDraft:
    """Build a ProxyLibraryDraft from a camelCase dict."""
    return ProxyLibraryDraft(
        host=str(d.get("host", "")).strip(),
        port=int(d.get("port", 0)),
        proxy_type=str(d.get("proxyType", d.get("proxy_type", "http"))),
        label=d.get("label"),
        username=d.get("username"),
        password=d.get("password"),
        enabled=bool(d.get("enabled", True)),
        notes=d.get("notes"),
    )


def _entry_to_response(
    entry: ProxyLibraryEntry,
    uid: int | None = None,
    shared_group_names: list[str] | None = None,
) -> dict[str, Any]:
    """Serialize an ORM entry to a camelCase dict for the frontend.

    When ``uid`` is given, additive ``mine`` and ``shared`` fields are
    included: ``mine`` = entry.owner_id == uid, ``shared`` = owner_id is None.
    ``sharedGroupNames`` mirrors the gateway CredentialResponse addition.
    """
    username = _load_secret(entry.username) if entry.username else None
    has_password = bool(entry.password)
    result: dict[str, Any] = {
        "id": entry.id,
        "label": entry.label,
        "host": entry.host,
        "port": entry.port,
        "proxyType": entry.proxy_type,
        "enabled": entry.enabled,
        "createdAt": entry.created_at,
        "updatedAt": entry.updated_at,
        "ownerId": entry.owner_id,
    }
    if username is not None:
        result["username"] = username
    # Proxy passwords are write-only credential material.  Runtime resolution
    # decrypts them server-side; ordinary list/get/mutation responses expose
    # only presence metadata so a shared-library listing cannot become a
    # credential export.
    result["hasPassword"] = has_password
    if entry.notes is not None:
        result["notes"] = entry.notes
    if entry.last_test_at is not None:
        result["lastTestAt"] = entry.last_test_at
    if entry.last_test_ok is not None:
        result["lastTestOk"] = entry.last_test_ok
    if entry.last_test_latency_ms is not None:
        result["lastTestLatencyMs"] = entry.last_test_latency_ms
    if entry.last_test_error is not None:
        result["lastTestError"] = entry.last_test_error
    if entry.last_test_ip is not None:
        result["lastTestIp"] = entry.last_test_ip
    if entry.last_test_location is not None:
        result["lastTestLocation"] = entry.last_test_location
    if uid is not None:
        result["mine"] = entry.owner_id == uid
        result["shared"] = entry.owner_id is None
    result["sharedGroupNames"] = shared_group_names or []
    return result


def _import_result_to_response(r: ProxyLibraryImportResult) -> dict[str, Any]:
    return {
        "totalLines": r.total_lines,
        "imported": r.imported,
        "skipped": r.skipped,
        "issues": [
            {"lineNo": i.line_no, "linePreview": i.line_preview, "reason": i.reason}
            for i in r.issues
        ],
        "items": [_entry_to_response(e) for e in r.items],
    }


def _visible_filter(uid: int | None, group_ids: list[str]):
    """WHERE clause: own OR instance-shared(NULL) OR shared into caller's groups."""
    if not group_ids:
        return or_(
            ProxyLibraryEntry.owner_id.is_(None),
            ProxyLibraryEntry.owner_id == uid,
        )
    return or_(
        ProxyLibraryEntry.owner_id.is_(None),
        ProxyLibraryEntry.owner_id == uid,
        ProxyLibraryEntry.id.in_(
            select(ProxyEntryGroupShare.entry_id).where(
                ProxyEntryGroupShare.group_id.in_(group_ids)
            )
        ),
    )


def _can_mutate_entry(entry: ProxyLibraryEntry, params: dict) -> bool:
    """Mutation authority for a proxy entry — stricter than visibility.

    Group/instance sharing authorizes server-side *use* of a proxy, never
    update/delete of the credential-bearing row.  Owner or admin only;
    desktop/no-auth remains the legacy single-operator mode (mirrors
    ``_can_export_proxy_secret``).
    """
    from stitch_backend.config import get_settings

    if not get_settings().auth_enabled:
        return True
    if params.get("_caller_role") == "admin":
        return True
    uid = params.get("_caller_user_id")
    return isinstance(uid, int) and entry.owner_id == uid


# ── CRUD ──────────────────────────────────────────────────────────────────────


@command("list_proxy_library", readonly=True)
async def cmd_list_proxy_library(db: AsyncSession, params: dict) -> list[dict]:
    """List all proxy library entries visible to the caller.

    Single LEFT JOIN to ``proxy_entry_group_shares`` + ``groups``
    populates ``sharedGroupNames`` on each item — no N+1.
    """
    uid = _caller_uid(params)

    group_ids = await group_ids_for_user(db, uid)
    stmt = (
        select(ProxyLibraryEntry, Group.name)
        .select_from(ProxyLibraryEntry)
        .outerjoin(
            ProxyEntryGroupShare,
            ProxyEntryGroupShare.entry_id == ProxyLibraryEntry.id,
        )
        .outerjoin(Group, Group.id == ProxyEntryGroupShare.group_id)
        .where(_visible_filter(uid, group_ids))
        .order_by(ProxyLibraryEntry.created_at)
    )
    result = await db.execute(stmt)

    # Aggregate: one entry per row, group names collected.
    entry_map: dict[str, ProxyLibraryEntry] = {}
    group_names_map: dict[str, list[str]] = {}
    for entry, gname in result.all():
        if entry.id not in entry_map:
            entry_map[entry.id] = entry
            group_names_map[entry.id] = []
        if gname is not None:
            group_names_map[entry.id].append(gname)

    return [
        _entry_to_response(
            entry_map[eid],
            uid=uid,
            shared_group_names=group_names_map[eid],
        )
        for eid in entry_map
    ]


@command("create_proxy_library_entry")
async def cmd_create_proxy_library_entry(db: AsyncSession, params: dict) -> dict:
    """Create a new proxy library entry from a draft."""
    uid = _caller_uid(params)
    draft = _draft_from_dict(params.get("draft", params))

    entry = entry_from_draft(draft)
    entry.owner_id = uid
    response = _entry_to_response(entry)  # capture plaintext before encrypt
    entry.username = _store_secret(entry.id, "username", entry.username)
    entry.password = _store_secret(entry.id, "password", entry.password)
    db.add(entry)
    await db.flush()
    return response


@command("create_or_get_proxy_library_entry")
async def cmd_create_or_get(db: AsyncSession, params: dict) -> dict:
    """Create entry or return existing one with same stable key."""
    uid = _caller_uid(params)
    draft = _draft_from_dict(params.get("draft", params))

    group_ids = await group_ids_for_user(db, uid)
    items = await load_proxy_library(db, uid, group_ids=group_ids)
    target_key = _draft_stable_key(draft)
    for existing in items:
        if _stable_key(existing) == target_key:
            return _entry_to_response(existing)
    entry = entry_from_draft(draft)
    entry.owner_id = uid
    response = _entry_to_response(entry)
    entry.username = _store_secret(entry.id, "username", entry.username)
    entry.password = _store_secret(entry.id, "password", entry.password)
    db.add(entry)
    await db.flush()
    return response


@command("update_proxy_library_entry")
async def cmd_update_proxy_library_entry(db: AsyncSession, params: dict) -> dict:
    """Update an existing proxy library entry."""
    uid = _caller_uid(params)
    req = params.get("request", params)
    entry_id = str(req.get("id", ""))
    draft = _draft_from_dict(req.get("draft", {}))

    group_ids = await group_ids_for_user(db, uid)
    result = await db.execute(
        select(ProxyLibraryEntry).where(
            and_(ProxyLibraryEntry.id == entry_id, _visible_filter(uid, group_ids))
        )
    )
    entry = result.scalar_one_or_none()
    if entry is None:
        raise ValueError(f"Proxy entry not found: {entry_id}")
    if not _can_mutate_entry(entry, params):
        raise StitchError(
            "Only the entry owner or an admin may modify this proxy entry"
        )
    apply_update(entry, draft)
    response = _entry_to_response(entry)  # plaintext after apply_update
    entry.username = _store_secret(entry.id, "username", entry.username)
    entry.password = _store_secret(entry.id, "password", entry.password)
    await db.flush()
    return response


@command("delete_proxy_library_entry")
async def cmd_delete_proxy_library_entry(db: AsyncSession, params: dict) -> dict:
    """Delete a proxy library entry."""
    uid = _caller_uid(params)
    req = params.get("request", params)
    entry_id = str(req.get("id", ""))

    group_ids = await group_ids_for_user(db, uid)
    result = await db.execute(
        select(ProxyLibraryEntry).where(
            and_(ProxyLibraryEntry.id == entry_id, _visible_filter(uid, group_ids))
        )
    )
    entry = result.scalar_one_or_none()
    if entry is None:
        return {"changed": False, "usage": {"profileAliases": [], "scenarioPaths": []}}
    if not _can_mutate_entry(entry, params):
        raise StitchError(
            "Only the entry owner or an admin may delete this proxy entry"
        )
    _keyring_delete(_keyring_account(entry_id, "username"))
    _keyring_delete(_keyring_account(entry_id, "password"))
    await db.delete(entry)
    return {"changed": True, "usage": {"profileAliases": [], "scenarioPaths": []}}


# ── Bulk import ───────────────────────────────────────────────────────────────


@command("import_proxy_library_bulk")
async def cmd_import_bulk(db: AsyncSession, params: dict) -> dict:
    """Import proxies from bulk text."""
    uid = _caller_uid(params)
    req = params.get("request", params)
    raw_text = str(req.get("text", ""))
    default_type = str(req.get("defaultType", "http"))
    default_enabled = bool(req.get("defaultEnabled", True))

    group_ids = await group_ids_for_user(db, uid)
    items = await load_proxy_library(db, uid, group_ids=group_ids)
    existing_count = len(items)
    result = import_lines(items, raw_text, default_type, default_enabled)
    # Encrypt + persist new entries (items[existing_count:])
    for entry in items[existing_count:]:
        entry.owner_id = uid
        entry.username = _store_secret(entry.id, "username", entry.username)
        entry.password = _store_secret(entry.id, "password", entry.password)
        db.add(entry)
    await db.flush()
    return _import_result_to_response(result)


@command("preview_proxy_library_bulk", readonly=True)
async def cmd_preview_bulk(db: AsyncSession, params: dict) -> dict:
    """Preview bulk import without saving."""
    uid = _caller_uid(params)
    req = params.get("request", params)
    raw_text = str(req.get("text", ""))
    default_type = str(req.get("defaultType", "http"))
    default_enabled = bool(req.get("defaultEnabled", True))

    group_ids = await group_ids_for_user(db, uid)
    items = await load_proxy_library(db, uid, group_ids=group_ids)
    copy = list(items)
    result = import_lines(copy, raw_text, default_type, default_enabled)
    return _import_result_to_response(result)


# ── Runtime URLs ──────────────────────────────────────────────────────────────


def _can_export_proxy_secret(entry: ProxyLibraryEntry, params: dict) -> bool:
    """Whether raw proxy credentials may leave the server for this caller.

    Group/instance sharing authorizes server-side use of a proxy, not bulk
    export of its username/password.  Desktop/no-auth remains the legacy
    single-operator mode.
    """
    from stitch_backend.config import get_settings

    if not get_settings().auth_enabled:
        return True
    if params.get("_caller_role") == "admin":
        return True
    uid = params.get("_caller_user_id")
    return isinstance(uid, int) and entry.owner_id == uid


@command("get_proxy_library_runtime_proxy_url", readonly=True, risk_categories=("secret_access",))
async def cmd_get_runtime_url(db: AsyncSession, params: dict) -> str | None:
    """Resolve a proxy library entry ID to a proxy URL.

    Caller must be owner OR member of a sharing group OR row instance-shared.
    """
    uid = _caller_uid(params)
    entry_id = str(params.get("id", ""))
    account_id = params.get("accountId")

    group_ids = await group_ids_for_user(db, uid)
    result = await db.execute(
        select(ProxyLibraryEntry).where(
            and_(ProxyLibraryEntry.id == entry_id, _visible_filter(uid, group_ids))
        )
    )
    entry = result.scalar_one_or_none()
    if entry is None or not entry.enabled:
        return None
    if not _can_export_proxy_secret(entry, params):
        return None
    if account_id is not None:
        affinity_url = await _account_affinity_url(db, str(account_id), entry, uid)
        if affinity_url is not None:
            return affinity_url
    return entry_to_proxy_url(entry)


async def _account_affinity_url(
    db: AsyncSession, account_id: str, entry: ProxyLibraryEntry, uid: int | None
) -> str | None:
    result = await db.execute(select(Account).where(Account.id == account_id))
    account = result.scalar_one_or_none()
    if account is None:
        return None
    if uid is not None and account.owner_id is not None and account.owner_id != uid:
        return None
    config = account.proxy_config or {}
    if config.get("proxy_library_id") != entry.id:
        return None
    username = config.get("username")
    if not username:
        return None
    password = _load_secret(entry.password) if entry.password else None
    auth = str(username)
    if password:
        auth += f":{password}"
    return f"{entry.proxy_type}://{auth}@{entry.host}:{entry.port}"


@command("get_proxy_library_runtime_proxy_map", readonly=True, risk_categories=("secret_access",))
async def cmd_get_runtime_map(db: AsyncSession, params: dict) -> dict[str, str]:
    """Get a map of entry ID → proxy URL for all enabled visible entries."""
    uid = _caller_uid(params)

    group_ids = await group_ids_for_user(db, uid)
    items = await load_proxy_library(db, uid, group_ids=group_ids)
    return {
        e.id: entry_to_proxy_url(e)
        for e in items
        if e.enabled and _can_export_proxy_secret(e, params)
    }


# ── Usage ─────────────────────────────────────────────────────────────────────


@register_command("get_proxy_library_usage")
async def cmd_get_usage(params: dict) -> dict:
    """Get usage info for a proxy entry (which accounts/scenarios reference it)."""
    return {"profileAliases": [], "scenarioPaths": []}


# ── Test ──────────────────────────────────────────────────────────────────────


@register_command("test_proxy_library_draft")
async def cmd_test_draft(params: dict) -> dict:
    """Test a proxy by making an HTTP request through it."""
    uid = _caller_uid(params)
    req = params.get("request", params)
    draft_data = req.get("draft", {})
    draft = _draft_from_dict(draft_data)
    persist = bool(req.get("persistResult", False))
    entry_id = req.get("proxyLibraryId")

    proxy_url = draft_to_proxy_url(draft)

    try:
        async with httpx.AsyncClient(proxy=proxy_url, timeout=15.0) as client:
            import time
            t0 = time.monotonic()
            resp = await client.get("https://httpbin.org/ip")
            latency = int((time.monotonic() - t0) * 1000)

        ip_data = resp.json()
        ip = ip_data.get("origin", "")
        success = resp.status_code == 200

        result = {
            "success": success,
            "responseTimeMs": latency,
            "ip": ip,
            "location": None,
            "error": None,
        }

        if persist and entry_id:
            await _persist_test_result(entry_id, success, latency, ip, None, None, uid, params=params)

        return result

    except Exception as exc:
        result = {
            "success": False,
            "responseTimeMs": None,
            "ip": None,
            "location": None,
            "error": str(exc),
        }

        if persist and entry_id:
            await _persist_test_result(entry_id, False, None, None, None, str(exc), uid, params=params)

        return result


async def _persist_test_result(
    entry_id: str,
    success: bool,
    latency_ms: int | None,
    ip: str | None,
    location: str | None,
    error: str | None,
    owner_id: int | None = None,
    *,
    params: dict | None = None,
) -> None:
    """Save test results to the proxy entry.

    Writing test metadata onto the row is still a mutation: skip silently
    when the caller lacks mutation authority (visible-but-shared entry).
    """

    async def _op(db):
        group_ids = await group_ids_for_user(db, owner_id)
        result = await db.execute(
            select(ProxyLibraryEntry).where(
                and_(ProxyLibraryEntry.id == entry_id, _visible_filter(owner_id, group_ids))
            )
        )
        entry = result.scalar_one_or_none()
        if entry is None:
            return
        if params is not None and not _can_mutate_entry(entry, params):
            return
        now = _now_iso()
        entry.last_test_at = now
        entry.last_test_ok = success
        entry.last_test_latency_ms = latency_ms
        entry.last_test_ip = ip
        entry.last_test_location = location
        entry.last_test_error = error
        entry.updated_at = now
        await db.flush()

    await run_in_session(_op)


# ── Save guard ────────────────────────────────────────────────────────────────


@command("ensure_proxy_save_use_allowed", readonly=True)
async def cmd_ensure_save_allowed(db: AsyncSession, params: dict) -> bool:
    """Check if a proxy was recently tested OK (save guard)."""
    uid = _caller_uid(params)
    req = params.get("request", params)
    entry_id = str(req.get("proxyLibraryId", ""))
    max_age = int(req.get("maxAgeSeconds", 300))

    import time as _time
    group_ids = await group_ids_for_user(db, uid)
    result = await db.execute(
        select(ProxyLibraryEntry).where(
            and_(ProxyLibraryEntry.id == entry_id, _visible_filter(uid, group_ids))
        )
    )
    entry = result.scalar_one_or_none()
    if entry is None:
        return False
    if entry.last_test_ok is not True:
        return False
    if not entry.last_test_at:
        return False
    try:
        from datetime import datetime
        tested = datetime.fromisoformat(entry.last_test_at.replace("Z", "+00:00"))
        age = (_time.time() - tested.timestamp())
        return age <= max_age
    except Exception:
        return False


# ── Parse ─────────────────────────────────────────────────────────────────────


@register_command("parse_proxy_library_input")
async def cmd_parse_input(params: dict) -> dict:
    """Parse a single proxy line into a draft."""
    req = params.get("request", params)
    raw = str(req.get("raw", ""))
    default_type = str(req.get("defaultType", "http"))

    try:
        draft = parse_proxy_line(raw, default_type)
        return {
            "label": draft.label,
            "host": draft.host,
            "port": draft.port,
            "username": draft.username,
            "password": draft.password,
            "proxyType": draft.proxy_type,
            "enabled": draft.enabled,
            "notes": draft.notes,
        }
    except ValueError as exc:
        raise ValueError(f"invalid_proxy_input|{exc}") from None


# ── Claim ─────────────────────────────────────────────────────────────────────


@register_command(
    "claim_proxy_library_entry",
    risk_categories=("secret_access", "control_plane_mutation"),
    approval_class="once",
)
async def cmd_claim_proxy_library_entry(params: dict) -> dict:
    """Claim a shared (owner_id NULL) proxy entry for the caller.

    Sets ``owner_id = caller uid`` ONLY when the current owner_id is
    NULL.  Caller must be authenticated (uid not None) else 400.
    """
    await ensure_permission(params, "action.claim")
    uid = _caller_uid(params)
    if uid is None:
        raise ValueError("Authentication required to claim a shared entry")
    entry_id = str(params.get("id", ""))

    async def _op(db):
        result = await db.execute(
            select(ProxyLibraryEntry).where(ProxyLibraryEntry.id == entry_id)
        )
        entry = result.scalar_one_or_none()
        if entry is None:
            raise ValueError(f"Proxy entry not found: {entry_id}")
        if entry.owner_id is not None:
            raise ValueError("not shared")
        entry.owner_id = uid
        await db.flush()
        return _entry_to_response(entry, uid=uid)

    return await run_in_session(_op)


# ═════════════════════════════════════════════════════════════════════════════
# proxy_share_group / proxy_unshare_group
# ═════════════════════════════════════════════════════════════════════════════


@register_command("proxy_share_group")
async def cmd_proxy_share_group(params: dict) -> dict:
    """Share a proxy entry to a group (entry owner + group member; idempotent)."""
    entry_id = params.get("entryId") or params.get("entry_id")
    group_id = params.get("groupId") or params.get("group_id")
    uid = _caller_uid(params)
    if not entry_id:
        raise StitchError("entryId is required")
    if not group_id:
        raise StitchError("groupId is required")

    async def _op(session):
        group = await get_group(session, group_id)
        if group is None:
            raise StitchError("Group not found")

        result = await session.execute(
            select(ProxyLibraryEntry).where(ProxyLibraryEntry.id == str(entry_id))
        )
        entry = result.scalar_one_or_none()
        if entry is None:
            raise StitchError("Proxy entry not found")

        if uid is not None:
            if entry.owner_id != uid:
                raise StitchError("Only the entry owner can share it")
            if not await is_member(session, group_id, uid):
                raise StitchError("Not a member of this group")

        existing = await session.execute(
            select(ProxyEntryGroupShare).where(
                and_(
                    ProxyEntryGroupShare.entry_id == str(entry_id),
                    ProxyEntryGroupShare.group_id == group_id,
                )
            )
        )
        if existing.scalar_one_or_none() is not None:
            return True

        share = ProxyEntryGroupShare(
            entry_id=str(entry_id),
            group_id=group_id,
        )
        session.add(share)
        await session.flush()
        return True

    await run_in_session(_op)
    return {"success": True}


@register_command("proxy_unshare_group")
async def cmd_proxy_unshare_group(params: dict) -> dict:
    """Unshare a proxy entry (entry owner OR group owner; idempotent)."""
    entry_id = params.get("entryId") or params.get("entry_id")
    group_id = params.get("groupId") or params.get("group_id")
    uid = _caller_uid(params)
    if not entry_id:
        raise StitchError("entryId is required")
    if not group_id:
        raise StitchError("groupId is required")

    async def _op(session):
        group = await get_group(session, group_id)
        if group is None:
            raise StitchError("Group not found")

        result = await session.execute(
            select(ProxyLibraryEntry).where(ProxyLibraryEntry.id == str(entry_id))
        )
        entry = result.scalar_one_or_none()
        if entry is None:
            raise StitchError("Proxy entry not found")

        if uid is not None:
            is_entry_owner = entry.owner_id == uid
            is_group_owner = group.owner_id == uid
            if not (is_entry_owner or is_group_owner):
                raise StitchError(
                    "Only the entry owner or group owner can unshare"
                )

        await session.execute(
            delete(ProxyEntryGroupShare).where(
                and_(
                    ProxyEntryGroupShare.entry_id == str(entry_id),
                    ProxyEntryGroupShare.group_id == group_id,
                )
            )
        )
        await session.flush()
        return True

    await run_in_session(_op)
    return {"success": True}
