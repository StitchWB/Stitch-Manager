"""WebSocket endpoint ``/api/events`` — bridges EventBus → frontend.

Every connected client receives every event emitted via :func:`event_bus.emit`.
Messages are JSON objects::

    {
        "event": "account.token_refreshed",
        "data":  {"account_id": "abc123", ...},
        "timestamp": "2026-06-15T12:34:56+00:00"
    }

Clients only *read* — there is no client → server protocol (yet).
"""

from __future__ import annotations

import asyncio
import logging
from time import monotonic
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from stitch_backend.core.event_bus import event_bus

logger = logging.getLogger(__name__)

events_router = APIRouter(tags=["Events"])

# Maximum messages buffered per client before the client is dropped
_WS_QUEUE_SIZE = 256
# Revalidate authenticated web sessions even when the bus is idle.  Desktop
# mode is intentionally unaffected because websocket_authorized() returns True
# there without touching the session store.
_WS_REVALIDATE_SECONDS = 45.0


def websocket_origin_allowed(origin: str | None, allowed_origins: set[str]) -> bool:
    """Browser websocket handshakes must come from configured frontend origins.

    Native/local clients often send no Origin header; browsers always do.  The
    check therefore constrains browser-cross-origin abuse without breaking the
    desktop shell or local non-browser clients.
    """
    return origin is None or origin in allowed_origins




async def websocket_user(ws: WebSocket):
    """Resolve the authenticated websocket user, or ``None`` for a local desktop owner.

    ``None`` is ambiguous by design at this layer: callers combine it with
    ``websocket_authorized`` for admission.  Remote or untrusted-proxy clients
    do not receive the desktop machine-owner shortcut merely because
    ``desktop_mode`` is set; their session cookie/token is still resolved so
    authenticated remote users can be admitted and filtered as themselves.
    """
    from stitch_backend.config import get_settings
    from stitch_backend.core.net_boundary import is_local_operator_connection

    settings = get_settings()
    if not settings.auth_enabled:
        return None
    if settings.desktop_mode and is_local_operator_connection(ws, settings):
        return None

    from stitch_backend.database import get_db
    from stitch_backend.domains.auth import service as auth_service
    from stitch_backend.domains.auth.helpers import COOKIE_NAME

    raw_token = ws.cookies.get(COOKIE_NAME, "")
    auth_header = ws.headers.get("authorization", "")
    if not raw_token and auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
    if not raw_token:
        return None
    async with get_db() as db:
        return await auth_service.resolve_session(db, raw_token)


async def websocket_authorized(ws: WebSocket) -> bool:
    """Require a valid session except for a genuine local machine-owner transport.

    Desktop mode intentionally keeps the local loopback machine-owner UX, but
    it is not a network authorization bypass: remote peers and clients behind
    an untrusted proxy must authenticate even when ``desktop_mode=True``.  When
    auth is disabled entirely there is no credential to check, so only the
    local transport is admitted.
    """
    from stitch_backend.config import get_settings
    from stitch_backend.core.net_boundary import is_local_operator_connection

    settings = get_settings()
    local_operator = is_local_operator_connection(ws, settings)
    if not settings.auth_enabled:
        return local_operator
    if settings.desktop_mode and local_operator:
        return True

    return await websocket_user(ws) is not None


def _first_present(data: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        value = data.get(name)
        if value not in (None, ""):
            return value
    return None


def _explicit_owner_id(data: dict[str, Any]) -> int | None:
    value = _first_present(data, ("ownerId", "owner_id", "userId", "user_id", "callerUserId"))
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def _account_visible_to_user(account_id: Any, user_id: int) -> bool:
    """Object-level account ownership check for websocket event fan-out."""
    try:
        from sqlalchemy import select

        from stitch_backend.database import get_db
        from stitch_backend.domains.accounts.models import Account

        async with get_db() as db:
            result = await db.execute(select(Account.owner_id).where(Account.id == str(account_id)))
            owner_id = result.scalar_one_or_none()
    except Exception:
        return False
    # NULL-owner accounts are instance-shared and visible to authenticated users;
    # user-owned rows are visible only to that user.
    return owner_id is None or int(owner_id) == user_id


def _registration_job_visible(job_id: Any, user_id: int) -> bool:
    try:
        from stitch_backend.domains.registration.service import registration_service

        job = registration_service.get_job(str(job_id)) if registration_service is not None else None
    except Exception:
        return False
    if not isinstance(job, dict):
        return False
    owner_id = job.get("owner_id")
    return isinstance(owner_id, int) and owner_id == user_id


async def websocket_event_visible(payload: dict[str, Any], user: Any) -> bool:
    """ Conservative per-user websocket fan-out filter for authenticated web mode.

    Desktop mode passes ``user=None`` and keeps machine-owner broadcast semantics.
    In multi-user mode non-admin users receive only:
      * events explicitly tagged with their user/owner id;
      * account events whose account is shared or owned by them;
      * registration events for jobs they own;
      * a small set of non-sensitive application lifecycle notifications.

    Operator telemetry (logs, gateway/proxy/credential/security/scheduler/plugin
    events) is admin-only because it routinely contains cross-user operational
    metadata even after secret redaction.
    """
    if user is None or getattr(user, "role", None) == "admin":
        return True

    event_name = str(payload.get("event") or "")
    data = payload.get("data")
    if not isinstance(data, dict):
        return False
    user_id = int(user.id)

    explicit_owner = _explicit_owner_id(data)
    if explicit_owner is not None:
        return explicit_owner == user_id

    if event_name in {"app.started", "app.stopping", "SETTINGS_UPDATED"}:
        return True

    if event_name.startswith("registration."):
        job_id = _first_present(data, ("jobId", "job_id"))
        if job_id is not None:
            return _registration_job_visible(job_id, user_id)
        account_id = _first_present(data, ("accountId", "account_id", "id"))
        if account_id is not None:
            return await _account_visible_to_user(account_id, user_id)
        return False

    if event_name.startswith("account") or event_name.startswith("accounts."):
        account_id = _first_present(data, ("accountId", "account_id", "id"))
        if account_id is not None:
            return await _account_visible_to_user(account_id, user_id)
        return False

    return False


@events_router.websocket("/events")
async def events_websocket(ws: WebSocket) -> None:
    """Long-lived WebSocket connection; broadcasts EventBus events."""
    from stitch_backend.config import get_settings

    origin = ws.headers.get("origin")
    allowed_origins = set(get_settings().cors_origin_list)
    if not websocket_origin_allowed(origin, allowed_origins):
        await ws.close(code=4403)
        logger.warning("WS client rejected: untrusted origin %s", origin)
        return
    user = await websocket_user(ws)
    if not await websocket_authorized(ws):
        await ws.close(code=4401)
        logger.warning("WS client rejected: missing or invalid session")
        return

    await ws.accept()
    logger.debug("WS client connected (total=%d)", event_bus.ws_client_count + 1)

    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=_WS_QUEUE_SIZE)
    event_bus.register_ws_client(queue)

    last_validated = monotonic()
    try:
        while True:
            # Wait for a message from the EventBus.  The timeout is not a
            # client-visible heartbeat; it is one of the periodic points at
            # which an authenticated web session is revalidated.  The same
            # deadline is checked before sends too: a busy event stream must
            # not keep a revoked session authorized merely because the queue
            # never goes idle.
            try:
                payload = await asyncio.wait_for(
                    queue.get(), timeout=_WS_REVALIDATE_SECONDS
                )
            except TimeoutError:
                if not await websocket_authorized(ws):
                    logger.info("WS client closed: session no longer valid")
                    await ws.close(code=4401)
                    break
                last_validated = monotonic()
                continue
            now = monotonic()
            if now - last_validated >= _WS_REVALIDATE_SECONDS:
                if not await websocket_authorized(ws):
                    logger.info("WS client closed: session no longer valid")
                    await ws.close(code=4401)
                    break
                last_validated = now
            if not await websocket_event_visible(payload, user):
                continue
            try:
                await ws.send_json(payload)
            except Exception:
                # Client went away mid-send
                break
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.debug("WS connection closed unexpectedly", exc_info=True)
    finally:
        event_bus.unregister_ws_client(queue)
        logger.debug("WS client disconnected (total=%d)", event_bus.ws_client_count)
