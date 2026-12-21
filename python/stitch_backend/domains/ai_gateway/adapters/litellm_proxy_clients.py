"""Per-proxy client factories for LiteLLM-backed adapters.

LiteLLM itself has no per-call egress-proxy parameter.  It does, however,
accept pre-built provider clients/handlers.  This module caches those objects
by the exact invocation shape so concurrent accounts can use different sticky
proxies without mutating process-wide proxy environment variables.
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

import httpx

_CACHE_SIZE = 32
_openai_clients: dict[str, Any] = {}
_anthropic_handlers: dict[str, Any] = {}
_close_tasks: set[asyncio.Task[Any]] = set()


def _key(*parts: object) -> str:
    raw = "\0".join(str(part) for part in parts)
    return hashlib.sha256(raw.encode()).hexdigest()


def _close_background(close_coro: Any) -> None:
    try:
        task = asyncio.create_task(close_coro)
    except RuntimeError:
        # No running loop (interpreter shutdown/unit-test control path).
        close_coro.close()
        return
    # Tasks are only weakly referenced by the loop; retain eviction closes
    # until completion so the underlying transport is reliably shut down.
    _close_tasks.add(task)
    task.add_done_callback(_close_tasks.discard)


def _evict_oldest(cache: dict[str, Any], close_attr: str) -> None:
    if len(cache) < _CACHE_SIZE:
        return
    _key, client = cache.pop(next(iter(cache)))
    close = getattr(client, close_attr, None)
    if callable(close):
        try:
            _close_background(close())
        except Exception:  # noqa: BLE001 — eviction is best-effort
            pass


def openai_client_for_proxy(
    *,
    proxy_url: str,
    base_url: str,
    secret: str,
    timeout: float,
) -> Any:
    """Return a cached ``openai.AsyncOpenAI`` bound to one egress proxy."""
    key = _key("openai", proxy_url, base_url, secret, timeout)
    cached = _openai_clients.get(key)
    if cached is not None:
        return cached

    from openai import AsyncOpenAI

    _evict_oldest(_openai_clients, "close")
    http_client = httpx.AsyncClient(
        proxy=proxy_url,
        timeout=timeout,
        follow_redirects=True,
    )
    client = AsyncOpenAI(
        api_key=secret,
        base_url=base_url,
        http_client=http_client,
        timeout=timeout,
        max_retries=0,
    )
    _openai_clients[key] = client
    return client


def anthropic_handler_for_proxy(*, proxy_url: str, timeout: float) -> Any:
    """Return a cached LiteLLM HTTP handler bound to one egress proxy."""
    key = _key("anthropic", proxy_url, timeout)
    cached = _anthropic_handlers.get(key)
    if cached is not None:
        return cached

    from litellm.llms.custom_httpx.http_handler import AsyncHTTPHandler

    _evict_oldest(_anthropic_handlers, "close")
    handler = AsyncHTTPHandler(
        timeout=timeout,
        transport=httpx.AsyncHTTPTransport(proxy=proxy_url),
    )
    _anthropic_handlers[key] = handler
    return handler
