"""Batch model probe for one endpoint or credential — one parallel sweep to a health table."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, select

from stitch_backend.core.command_decorator import command
from stitch_backend.domains.ai_gateway.adapters.base import get_adapter
from stitch_backend.domains.ai_gateway.commands._common import (
    _caller_uid,
    _owner_filter,
)
from stitch_backend.domains.ai_gateway.credential_proxy import (
    resolve_credential_proxy_url,
)
from stitch_backend.domains.ai_gateway.models import Credential, ProviderEndpoint
from stitch_backend.domains.ai_gateway.routing_engine import (
    invalidate_resolve_caches,
)
from stitch_backend.domains.ai_gateway.schemas.probe_models import (
    ProbeEndpointModelsRequest,
    RefreshEndpointModelsRequest,
)
from stitch_backend.domains.ai_gateway.service import (
    CredentialModelAccessService,
    CredentialService,
    ProviderEndpointService,
    UpstreamModelService,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from stitch_backend.domains.ai_gateway.adapters.base import ProviderAdapter

# 16x16 solid-red PNG: deterministic vision probe, no outbound fetch.
VISION_PROBE_IMAGE = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR42mP4z8BAEmIY1TCqYfhqAACQ+f8B8u7oVwAAAABJRU5ErkJggg=="
)
VISION_PROBE_PROMPT = "What color is this image? Reply with one word."
VISION_PROBE_ANSWER = "red"
DEFAULT_PROBE_PROMPT = "ping"
TEXT_CAP = 300
DENIED_REASONS = frozenset({"model_not_found", "model_access_denied"})


def _proxy_kwargs(proxy_url: str | None) -> dict[str, str]:
    """Omit the adapter kwarg unless a per-account proxy was resolved."""
    return {"proxy_url": proxy_url} if proxy_url else {}


def _extract_text(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    choices = data.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        message = choices[0].get("message")
        if isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, str):
                return content
    return None


def _messages(prompt: str, image_url: str | None) -> list[dict[str, Any]]:
    if image_url:
        content: Any = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": image_url}},
        ]
    else:
        content = prompt
    return [{"role": "user", "content": content}]


def _redact(text: str, secret: str) -> str:
    if secret and secret in text:
        text = text.replace(secret, "***REDACTED***")
    return text[:TEXT_CAP]


async def _probe_one(
    adapter: ProviderAdapter,
    *,
    base_url: str,
    secret: str,
    default_headers: dict[str, str] | None,
    model: str,
    max_tokens: int,
    prompt: str | None,
    image_url: str | None,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    start = time.monotonic()
    question = VISION_PROBE_PROMPT if image_url else (prompt or DEFAULT_PROBE_PROMPT)
    try:
        data = await adapter.invoke(
            base_url=base_url,
            secret=secret,
            model=model,
            messages=_messages(question, image_url),
            stream=False,
            default_headers=default_headers,
            max_tokens=max_tokens,
            **_proxy_kwargs(proxy_url),
        )
    except Exception as exc:
        classified = adapter.classify_error(exc)
        return {
            "model": model,
            "ok": False,
            "reason": classified.category,
            "latencyMs": int((time.monotonic() - start) * 1000),
            "multimodalOk": False if image_url else None,
            "text": None,
        }

    text = _extract_text(data)
    row: dict[str, Any] = {
        "model": model,
        "ok": True,
        "reason": "ok",
        "latencyMs": int((time.monotonic() - start) * 1000),
        "multimodalOk": None,
        "text": _redact(text, secret) if text else None,
    }
    if image_url:
        row["multimodalOk"] = text is not None and VISION_PROBE_ANSWER in text.lower()
    return row


async def probe_models(
    adapter: ProviderAdapter,
    *,
    base_url: str,
    secret: str,
    default_headers: dict[str, str] | None,
    models: list[str],
    concurrency: int,
    max_tokens: int,
    prompt: str | None,
    vision_models: list[str] | None,
    include_multimodal: bool,
    budget: float,
    proxy_url: str | None = None,
) -> list[dict[str, Any]]:
    """Probe every model in parallel (bounded) and return one health row each."""
    vision = set(vision_models or ())
    semaphore = asyncio.Semaphore(concurrency)
    deadline = time.monotonic() + budget

    async def _one(model: str) -> dict[str, Any]:
        async with semaphore:
            if time.monotonic() >= deadline:
                return {
                    "model": model,
                    "ok": False,
                    "reason": "budget_exhausted",
                    "latencyMs": None,
                    "multimodalOk": None,
                    "text": None,
                }
            wants_image = include_multimodal or model in vision
            remaining = deadline - time.monotonic()
            try:
                return await asyncio.wait_for(
                    _probe_one(
                        adapter,
                        base_url=base_url,
                        secret=secret,
                        default_headers=default_headers,
                        model=model,
                        max_tokens=max_tokens,
                        prompt=prompt,
                        image_url=VISION_PROBE_IMAGE if wants_image else None,
                        proxy_url=proxy_url,
                    ),
                    timeout=max(remaining, 0.1),
                )
            except TimeoutError:
                return {
                    "model": model,
                    "ok": False,
                    "reason": "budget_exhausted",
                    "latencyMs": None,
                    "multimodalOk": None,
                    "text": None,
                }

    outcomes = await asyncio.gather(*(_one(m) for m in models), return_exceptions=True)
    rows: list[dict[str, Any]] = []
    for model, outcome in zip(models, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            rows.append({
                "model": model,
                "ok": False,
                "reason": "unknown",
                "latencyMs": None,
                "multimodalOk": None,
                "text": None,
            })
        else:
            rows.append(outcome)
    return rows


def _endpoint_context(
    endpoint: Any,
    credential_id: str,
    secret: str,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    return {
        "endpoint_id": endpoint.id,
        "credential_id": credential_id,
        "adapter_type": endpoint.adapter_type,
        "base_url": endpoint.base_url,
        "default_headers": endpoint.default_headers,
        "secret": secret,
        "proxy_url": proxy_url,
    }


async def _resolve_target(
    db: AsyncSession, req: ProbeEndpointModelsRequest, owner_id: int | None
) -> dict[str, Any] | None:
    endpoint_svc = ProviderEndpointService(db)
    cred_svc = CredentialService(db)

    if req.credential_id:
        # IDOR guard — the credential must pass _owner_filter before its
        # secret may be loaded and used for probing (same check as
        # ``test_credential_connection``).
        result = await db.execute(
            select(Credential).where(
                and_(
                    Credential.id == req.credential_id,
                    _owner_filter(Credential, owner_id),
                )
            )
        )
        credential = result.scalar_one_or_none()
        if credential is None:
            return None
        endpoint = await endpoint_svc.get_by_pk(credential.provider_endpoint_id)
        secret = await cred_svc.get_secret_for_invocation(credential.id)
        if endpoint is None or not secret:
            return None
        proxy_url = await resolve_credential_proxy_url(db, credential, secret)
        return _endpoint_context(endpoint, credential.id, secret, proxy_url)

    if req.endpoint_id:
        # IDOR guard — the endpoint (and the credential picked to sign the
        # probe) must both be visible to the caller.  ``refresh_endpoint_models``
        # persists through this target, so the filter gates the write too.
        ep_result = await db.execute(
            select(ProviderEndpoint).where(
                and_(
                    ProviderEndpoint.id == req.endpoint_id,
                    _owner_filter(ProviderEndpoint, owner_id),
                )
            )
        )
        endpoint = ep_result.scalar_one_or_none()
        if endpoint is None:
            return None
        cred_result = await db.execute(
            select(Credential).where(
                and_(
                    Credential.provider_endpoint_id == endpoint.id,
                    _owner_filter(Credential, owner_id),
                )
            )
        )
        credentials = list(cred_result.scalars().all())
        usable = next(
            (c for c in credentials if c.enabled and c.runtime_status == "active"), None
        ) or next((c for c in credentials if c.enabled), None)
        if usable is None:
            return None
        secret = await cred_svc.get_secret_for_invocation(usable.id)
        if not secret:
            return None
        proxy_url = await resolve_credential_proxy_url(db, usable, secret)
        return _endpoint_context(endpoint, usable.id, secret, proxy_url)

    if not req.base_url:
        return None
    return {
        "endpoint_id": None,
        "credential_id": None,
        "adapter_type": req.adapter_type or "openai_compatible",
        "base_url": req.base_url.strip().rstrip("/"),
        "default_headers": None,
        "secret": req.api_key or "",
    }


async def _resolve_models(
    db: AsyncSession, req: ProbeEndpointModelsRequest, target: dict[str, Any]
) -> list[str]:
    if req.models:
        models = list(req.models)
    else:
        models = []
        if target["endpoint_id"]:
            rows = await UpstreamModelService(db).list_models(target["endpoint_id"])
            models = [row.upstream_model_id for row in rows if row.enabled]
        if not models:
            adapter = get_adapter(target["adapter_type"])
            try:
                models = await adapter.list_models(
                    base_url=target["base_url"],
                    secret=target["secret"],
                    default_headers=target["default_headers"],
                    **_proxy_kwargs(target.get("proxy_url")),
                )
            except Exception:
                models = []
    if req.filter_prefix:
        models = [m for m in models if m.startswith(req.filter_prefix)]
    return models


def _access_status(reason: str) -> str:
    if reason == "ok":
        return "available"
    if reason in DENIED_REASONS:
        return "denied"
    return "temporarily_unavailable"


def _capabilities(row: dict[str, Any], now: str) -> dict[str, Any]:
    caps: dict[str, Any] = {"source": "probe", "verified_at": now}
    if row.get("multimodalOk") is not None:
        caps["supports_vision"] = bool(row["multimodalOk"])
    if row.get("ok") and row.get("latencyMs") is not None:
        caps["probe_latency_ms"] = int(row["latencyMs"])
    return caps


async def _sweep(
    db: AsyncSession, req: ProbeEndpointModelsRequest, owner_id: int | None
) -> tuple[dict[str, Any] | None, list[str], list[str], list[dict[str, Any]]]:
    target = await _resolve_target(db, req, owner_id)
    if target is None:
        return None, [], [], []
    catalog = await _resolve_models(db, req, target)
    selected = catalog[: req.limit] if req.limit > 0 else list(catalog)
    rows = await probe_models(
        get_adapter(target["adapter_type"]),
        base_url=target["base_url"],
        secret=target["secret"],
        default_headers=target["default_headers"],
        models=selected,
        concurrency=req.concurrency,
        max_tokens=req.max_tokens,
        prompt=req.prompt,
        vision_models=req.vision_models,
        include_multimodal=req.include_multimodal,
        budget=req.budget_seconds,
        proxy_url=target.get("proxy_url"),
    )
    return target, catalog, selected, rows


@command("probe_endpoint_models", readonly=True, timeout=-1)
async def cmd_probe_endpoint_models(
    db: AsyncSession, params: dict
) -> dict:
    """Probe every (or filtered) model of an endpoint in a single parallel sweep."""
    req = ProbeEndpointModelsRequest.model_validate(params)
    owner_id = _caller_uid(params)
    target, catalog, selected, rows = await _sweep(db, req, owner_id)
    if target is None:
        return {"ok": False, "error": "target not found or has no usable credential"}
    return {
        "ok": True,
        "endpointId": target["endpoint_id"],
        "credentialId": target["credential_id"],
        "catalogCount": len(catalog),
        "probedCount": sum(1 for row in rows if row["ok"]),
        "truncated": len(catalog) > len(selected),
        "models": rows,
    }


async def _persist_refresh(
    db: AsyncSession,
    target: dict[str, Any],
    rows: list[dict[str, Any]],
    *,
    now: str,
) -> dict[str, Any]:
    endpoint_id = target["endpoint_id"]
    credential_id = target["credential_id"]
    if not endpoint_id or not credential_id:
        return {"persisted": False}

    model_svc = UpstreamModelService(db)
    access_svc = CredentialModelAccessService(db)
    existing = {m.upstream_model_id: m for m in await model_svc.list_models(endpoint_id)}
    prior_status = {
        a.upstream_model_id: a.status
        for a in await access_svc.list_access(credential_id=credential_id)
    }

    changes: list[dict[str, str]] = []
    for row in rows:
        current = existing.get(row["model"])
        capabilities = dict(current.capabilities or {}) if current else {}
        capabilities.update(_capabilities(row, now))
        upstream = await model_svc.upsert_model(
            endpoint_id,
            row["model"],
            discovery_source="probe",
            capabilities=capabilities,
        )
        status = _access_status(row["reason"])
        await access_svc.upsert_access(
            credential_id,
            upstream.id,
            status=status,
            last_error=None if row["ok"] else row["reason"],
        )
        previous = prior_status.get(upstream.id)
        if previous is not None and previous != status:
            changes.append({"model": row["model"], "from": previous, "to": status})

    await db.flush()
    # Access-row statuses gate routing; a persisted sweep must invalidate
    # cached resolutions or a freshly re-probed pair keeps its old mark.
    invalidate_resolve_caches()
    return {"persisted": True, "statusChanges": changes}


@command("refresh_endpoint_models", timeout=-1)
async def cmd_refresh_endpoint_models(
    db: AsyncSession, params: dict
) -> dict:
    """Probe an endpoint's models and persist health + capabilities into the catalog."""
    req = RefreshEndpointModelsRequest.model_validate(params)
    owner_id = _caller_uid(params)
    target, catalog, selected, rows = await _sweep(db, req, owner_id)
    if target is None:
        return {"ok": False, "error": "target not found or has no usable credential"}

    persisted = await _persist_refresh(
        db, target, rows, now=datetime.now(UTC).isoformat()
    )
    return {
        "ok": True,
        "endpointId": target["endpoint_id"],
        "credentialId": target["credential_id"],
        "catalogCount": len(catalog),
        "probedCount": sum(1 for row in rows if row["ok"]),
        "truncated": len(catalog) > len(selected),
        "models": rows,
        **persisted,
    }
