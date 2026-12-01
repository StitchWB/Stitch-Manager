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
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from stitch_backend.core.event_bus import event_bus

logger = logging.getLogger(__name__)

events_router = APIRouter(tags=["Events"])

# Maximum messages buffered per client before the client is dropped
_WS_QUEUE_SIZE = 256


def websocket_origin_allowed(origin: str | None, allowed_origins: set[str]) -> bool:
    """Browser websocket handshakes must come from configured frontend origins.

    Native/local clients often send no Origin header; browsers always do.  The
    check therefore constrains browser-cross-origin abuse without breaking the
    desktop shell or local non-browser clients.
    """
    return origin is None or origin in allowed_origins


async def websocket_authorized(ws: WebSocket) -> bool:
    """Require a valid user session on authenticated non-desktop deployments.

    Desktop mode intentionally keeps the local machine-owner trust model.  Web
    deployments must not broadcast operational events to an unauthenticated
    network client merely because it can reach the port.
    """
    from stitch_backend.config import get_settings

    settings = get_settings()
    if not settings.auth_enabled or settings.desktop_mode:
        return True

    from stitch_backend.database import get_db
    from stitch_backend.domains.auth import service as auth_service
    from stitch_backend.domains.auth.helpers import COOKIE_NAME

    raw_token = ws.cookies.get(COOKIE_NAME, "")
    auth_header = ws.headers.get("authorization", "")
    if not raw_token and auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
    if not raw_token:
        return False
    async with get_db() as db:
        user = await auth_service.resolve_session(db, raw_token)
    return user is not None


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
    if not await websocket_authorized(ws):
        await ws.close(code=4401)
        logger.warning("WS client rejected: missing or invalid session")
        return

    await ws.accept()
    logger.debug("WS client connected (total=%d)", event_bus.ws_client_count + 1)

    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=_WS_QUEUE_SIZE)
    event_bus.register_ws_client(queue)

    try:
        while True:
            # Wait for a message from the EventBus
            payload = await queue.get()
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
