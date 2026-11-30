"""Gateway liveness/substitution hygiene regressions.

Covers the drift found by the gateway audit:

* ``/v1/models`` must not advertise unroutable models — listing requires an
  enabled RouteTarget -> enabled UpstreamModel -> enabled endpoint -> at
  least one ``available`` access row on an enabled, pool-visible credential.
* Catalog-mutating commands must invalidate the resolve cache; a cached
  resolution must never resurrect a disabled/deleted route.
* Mid-stream SSE error frames are failure evidence, not silent success.
* Live-traffic failures must carry the real ``http_status`` into
  ``record_result`` so 5xx-carried entitlement envelopes stay transient
  instead of permanently denying the pair.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from stitch_backend.database import Base
from stitch_backend.domains.ai_gateway import (
    account_ledger,
    credential_state,
    model_latency,
    model_liveness,
    routing_engine,
)
from stitch_backend.domains.ai_gateway.adapters.base import ClassifiedError
from stitch_backend.domains.ai_gateway.models import (
    AIGatewayAccountCap,
    AIGatewayAccountUsage,
    Credential,
    CredentialGroupShare,  # noqa: F401 - FK metadata
    CredentialModelAccess,
    CredentialSecret,
    ProviderEndpoint,
    PublicModel,
    RoleChainEntry,
    RouteTarget,
    UpstreamModel,
)
from stitch_backend.domains.ai_gateway.routing_engine import RoutingEngine
from stitch_backend.domains.ai_gateway.service import (
    CredentialModelAccessService,
    CredentialService,
    ProviderEndpointService,
    PublicModelService,
    RouteTargetService,
    UpstreamModelService,
)
from stitch_backend.domains.ai_proxy.models import AiProxyRequestLog
from stitch_backend.domains.auth.models import User  # noqa: F401 - FK metadata
from stitch_backend.domains.groups.models import Group, GroupMember  # noqa: F401 - FK metadata

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncSession

_DOMAIN_TABLES = [
    User.__table__,
    Group.__table__,
    GroupMember.__table__,
    CredentialGroupShare.__table__,
    ProviderEndpoint.__table__,
    Credential.__table__,
    CredentialSecret.__table__,
    UpstreamModel.__table__,
    CredentialModelAccess.__table__,
    PublicModel.__table__,
    RouteTarget.__table__,
    RoleChainEntry.__table__,
    AIGatewayAccountUsage.__table__,
    AIGatewayAccountCap.__table__,
    AiProxyRequestLog.__table__,
]


@pytest.fixture
async def db_session(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'liveness.db'}",
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(sync_conn, tables=_DOMAIN_TABLES),
        )
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def _reset_in_memory_state():
    credential_state.metrics_store.reset()
    account_ledger.reset_affinity()
    model_latency.model_latency_tracker.reset()
    model_liveness.model_liveness_tracker.reset()
    yield
    credential_state.metrics_store.reset()
    account_ledger.reset_affinity()
    model_latency.model_latency_tracker.reset()
    model_liveness.model_liveness_tracker.reset()


async def _seed_route(
    db_session: AsyncSession,
    *,
    model_id: str = "gpt-4",
    public_model: str = "vision-best",
):
    endpoint = await ProviderEndpointService(db_session).create_endpoint(
        name="Test",
        adapter_type="openai_compatible",
        base_url="https://api.test.com/v1",
    )
    cred = await CredentialService(db_session).create_credential(
        endpoint.id,
        "key-1",
        "api_key",
        "sk-test",
    )
    upstream = await UpstreamModelService(db_session).upsert_model(
        endpoint.id,
        model_id,
        capabilities={},
    )
    await CredentialModelAccessService(db_session).upsert_access(
        cred.id,
        upstream.id,
        status="available",
    )
    pub = await PublicModelService(db_session).create_public_model(
        public_model,
        display_name=public_model,
    )
    target = await RouteTargetService(db_session).create_target(
        pub.id, upstream.id, priority=10,
    )
    await db_session.commit()
    return endpoint, cred, upstream, pub, target


async def _listed_models(db_session: AsyncSession) -> list[str]:
    engine = RoutingEngine()
    models = await engine.get_available_public_models(db_session)
    return [m.id for m in models]


# ═══════════════════════════════════════════════════════════════════════════
# /v1/models must not advertise unroutable models
# ═══════════════════════════════════════════════════════════════════════════


async def test_models_listing_requires_enabled_route_target(db_session):
    _endpoint, _cred, _upstream, _pub, target = await _seed_route(db_session)
    assert "vision-best" in await _listed_models(db_session)

    target.enabled = False
    await db_session.commit()

    assert "vision-best" not in await _listed_models(db_session)


async def test_models_listing_requires_enabled_upstream_model(db_session):
    _endpoint, _cred, upstream, _pub, _target = await _seed_route(db_session)
    upstream.enabled = False
    await db_session.commit()

    assert "vision-best" not in await _listed_models(db_session)


async def test_models_listing_requires_enabled_endpoint(db_session):
    endpoint, _cred, _upstream, _pub, _target = await _seed_route(db_session)
    endpoint.enabled = False
    await db_session.commit()

    assert "vision-best" not in await _listed_models(db_session)


async def test_models_listing_requires_available_access_row(db_session):
    _endpoint, cred, upstream, _pub, _target = await _seed_route(db_session)
    access_svc = CredentialModelAccessService(db_session)
    await access_svc.upsert_access(cred.id, upstream.id, status="denied")
    await db_session.commit()

    assert "vision-best" not in await _listed_models(db_session)


async def test_models_listing_requires_enabled_credential(db_session):
    _endpoint, cred, _upstream, _pub, _target = await _seed_route(db_session)
    cred.enabled = False
    await db_session.commit()

    assert "vision-best" not in await _listed_models(db_session)


async def test_models_listing_survives_when_one_of_two_targets_lives(db_session):
    endpoint, cred, upstream, pub, _target = await _seed_route(db_session)
    dead = await UpstreamModelService(db_session).upsert_model(
        endpoint.id, "gpt-4-dead", capabilities={},
    )
    await CredentialModelAccessService(db_session).upsert_access(
        cred.id, dead.id, status="available",
    )
    dead_target = await RouteTargetService(db_session).create_target(
        pub.id, dead.id, priority=5,
    )
    dead_target.enabled = False
    await db_session.commit()

    assert "vision-best" in await _listed_models(db_session)


async def test_public_model_with_zero_targets_is_not_listed(db_session):
    await PublicModelService(db_session).create_public_model(
        "orphan", display_name="orphan",
    )
    await db_session.commit()

    assert "orphan" not in await _listed_models(db_session)


# ═══════════════════════════════════════════════════════════════════════════
# Resolve-cache invalidation on catalog mutations
# ═══════════════════════════════════════════════════════════════════════════

# Commands that write catalog rows consumed by RoutingEngine.route must bump
# the resolve-cache generation.  The enumeration test below fails when a new
# mutating command lands outside either classification — that IS the gate.
_MUST_INVALIDATE = {
    "create_provider_endpoint",
    "update_provider_endpoint",
    "delete_provider_endpoint",
    "create_credential",
    "update_credential",
    "delete_credential",
    "rotate_credential_secret",
    "create_upstream_model",
    "update_upstream_model",
    "delete_upstream_model",
    "upsert_credential_model_access",
    "delete_credential_model_access",
    "create_public_model",
    "update_public_model",
    "delete_public_model",
    "merge_public_models",
    "unmerge_route_target",
    "create_route_target",
    "update_route_target",
    "delete_route_target",
    "upsert_role_chain_entry",
    "disable_role_chain_entry",
    "reset_role_chain_entry_to_default",
    "save_connection",
    "import_opencode_providers",
    "refresh_endpoint_models",
    "gateway_claim_legacy",
    "gateway_set_instance_shared",
    "gateway_import_payload",
}

# Non-readonly ai_gateway commands that legitimately do not touch the resolve
# cache (proxy keys, probes that only read, quota transitions which emit
# ``credential.state_changed`` themselves, migration backfill).
_NO_CATALOG_EFFECT = {
    "proxy_keys_list",
    "proxy_keys_create",
    "proxy_keys_revoke",
    "test_credential_connection",
    "refresh_endpoint_quota",
    "discover_models_for_endpoint",
    "migrate_ai_gateway_legacy_data",
    "gateway_export_payload",
}


def _gateway_mutating_commands() -> list[str]:
    import stitch_backend.domains.ai_gateway.commands  # noqa: F401 - registration side effect
    from stitch_backend.core.command_registry import (
        _COMMAND_REGISTRY,
        get_command_meta,
    )

    mutating: list[str] = []
    for name, handler in _COMMAND_REGISTRY.items():
        module = getattr(handler, "__module__", "") or ""
        if not module.startswith("stitch_backend.domains.ai_gateway"):
            continue
        if get_command_meta(name).readonly:
            continue
        mutating.append(name)
    return sorted(mutating)


def test_every_gateway_mutation_is_classified_for_cache_invalidation():
    mutating = set(_gateway_mutating_commands())
    classified = _MUST_INVALIDATE | _NO_CATALOG_EFFECT
    unclassified = mutating - classified
    assert not unclassified, (
        "new mutating ai_gateway commands must be classified for "
        "resolve-cache invalidation: " + ", ".join(sorted(unclassified))
    )


def test_gateway_mutating_commands_are_write_guarded():
    """Every mutating ai_gateway command must be in WRITE_COMMANDS — the
    MCP/CLI invoke path consults that set for the autonomy/kill-switch
    guard and the critical journal.  The set used to drift; the derived
    view makes this a tautology, and the test pins the invariant."""
    from stitch_backend.core.invoke import WRITE_COMMANDS

    missing = [n for n in _gateway_mutating_commands() if n not in WRITE_COMMANDS]
    assert not missing, (
        "mutating ai_gateway commands missing the WRITE_COMMANDS guard: "
        + ", ".join(missing)
    )


def test_write_commands_match_readonly_metadata():
    """Anti-drift gate: ``name in WRITE_COMMANDS`` == ``not readonly`` for
    every registered command — WRITE_COMMANDS must stay derived from the
    command registry, not a hand-maintained list."""
    import stitch_backend.domains.ai_gateway.commands  # noqa: F401
    from stitch_backend.core.command_registry import (
        _COMMAND_REGISTRY,
        get_command_meta,
    )
    from stitch_backend.core.invoke import WRITE_COMMANDS

    mismatched = [
        name
        for name in _COMMAND_REGISTRY
        if (name in WRITE_COMMANDS) == get_command_meta(name).readonly
    ]
    assert not mismatched, (
        "WRITE_COMMANDS no longer mirrors readonly metadata: "
        + ", ".join(sorted(mismatched))
    )


def test_classified_commands_actually_invalidate():
    """Sabotage gate: each must-invalidate command's source must contain the
    invalidation call or a state-changed event emission."""
    import inspect

    import stitch_backend.domains.ai_gateway.commands  # noqa: F401
    from stitch_backend.core.command_registry import _COMMAND_REGISTRY

    missing: list[str] = []
    for name in sorted(_MUST_INVALIDATE):
        handler = _COMMAND_REGISTRY.get(name)
        if handler is None:
            continue
        source = inspect.getsource(inspect.getmodule(handler)) if handler.__module__ else ""
        if (
            "invalidate_resolve_caches" not in source
            and "models_changed" not in source
            and "state_changed" not in source
        ):
            missing.append(name)
    assert not missing, (
        "commands classified as cache-invalidating have no invalidation "
        "signal in their module source: " + ", ".join(missing)
    )


async def test_update_public_model_invalidates_resolve_cache(db_session):
    import stitch_backend.domains.ai_gateway.commands.public_models as pub_cmds

    _endpoint, _cred, _upstream, pub, _target = await _seed_route(db_session)
    before = routing_engine._resolve_cache_generation

    await pub_cmds.cmd_update_public_model.__wrapped__(
        db_session, {"id": pub.id, "enabled": False},
    )
    assert routing_engine._resolve_cache_generation > before


async def test_update_upstream_model_invalidates_resolve_cache(db_session):
    import stitch_backend.domains.ai_gateway.commands.upstream_models as up_cmds

    _endpoint, _cred, upstream, _pub, _target = await _seed_route(db_session)
    before = routing_engine._resolve_cache_generation

    await up_cmds.cmd_update_upstream_model.__wrapped__(
        db_session, {"id": upstream.id, "enabled": False},
    )
    assert routing_engine._resolve_cache_generation > before


async def test_update_provider_endpoint_invalidates_resolve_cache(db_session):
    import stitch_backend.domains.ai_gateway.commands.endpoints as ep_cmds

    endpoint, _cred, _upstream, _pub, _target = await _seed_route(db_session)
    before = routing_engine._resolve_cache_generation

    # A non-enabled field edit must invalidate too (base_url would need DNS
    # resolution in the validator; name exercises the same code path).
    await ep_cmds.cmd_update_provider_endpoint.__wrapped__(
        db_session, {"id": endpoint.id, "name": "Renamed"},
    )
    assert routing_engine._resolve_cache_generation > before


async def test_merge_public_models_invalidates_resolve_cache(db_session):
    import stitch_backend.domains.ai_gateway.commands.public_models as pub_cmds

    _endpoint, _cred, _upstream, pub, _target = await _seed_route(db_session)
    await PublicModelService(db_session).create_public_model(
        "sink", display_name="sink",
    )
    await db_session.commit()
    before = routing_engine._resolve_cache_generation

    await pub_cmds.cmd_merge_public_models.__wrapped__(
        db_session, {"sourceId": pub.id, "targetId": "sink"},
    )
    assert routing_engine._resolve_cache_generation > before


# ═══════════════════════════════════════════════════════════════════════════
# Mid-stream SSE error frames are failure evidence
# ═══════════════════════════════════════════════════════════════════════════


async def _run_guard_stream(lines: list[str]):
    """Feed *lines* through LiteLLMExecutor._guard_stream and collect the
    ``record_result`` calls it triggers."""
    from stitch_backend.domains.ai_proxy.litellm_executor import LiteLLMExecutor

    recorded: list[dict[str, Any]] = []

    class _SpyEngine:
        async def record_result(self, session, **kwargs):
            recorded.append(kwargs)

    class _Adapter:
        def classify_error(self, exc: BaseException, **kwargs: Any) -> Any:
            return ClassifiedError(
                category="server_error",
                is_endpoint_wide=False,
                is_model_specific=True,
                scope="key",
            )

    credential = SimpleNamespace(id="cred-1", account_group=None)
    endpoint = SimpleNamespace(id="ep-1")
    upstream = SimpleNamespace(id="um-1", upstream_model_id="m-1")
    routing_result = SimpleNamespace(
        credential=credential,
        endpoint=endpoint,
        upstream_model=upstream,
        adapter=_Adapter(),
        secret="sk-test",
        probe_lease=None,
    )

    executor = LiteLLMExecutor.__new__(LiteLLMExecutor)
    executor._routing_engine = _SpyEngine()  # type: ignore[attr-defined]

    async def _stream():
        for line in lines:
            yield line

    collected: list[str] = []
    raised: BaseException | None = None
    try:
        async for line in executor._guard_stream(
            _stream(), routing_result,
        ):
            collected.append(line)
    except BaseException as exc:  # noqa: BLE001 - test wants the type
        raised = exc
    return collected, raised, recorded


async def test_midstream_error_frame_raises_and_records_failure():
    from stitch_backend.domains.ai_proxy.litellm_streaming import (
        UpstreamErrorFrameError,
    )

    lines = [
        'data: {"choices":[{"delta":{"content":"hello"}}]}',
        'data: {"error":{"message":"upstream blew up","type":"server_error"}}',
    ]
    collected, raised, recorded = await _run_guard_stream(lines)

    assert collected == [lines[0]]
    assert isinstance(raised, UpstreamErrorFrameError)
    assert recorded, "mid-stream error frame must write health evidence"
    assert recorded[0]["error"] is not None
    assert recorded[0]["upstream_model_id"] == "um-1"


async def test_first_line_error_frame_raises_without_recording():
    """An error frame before any content is failover-safe: the guard must not
    record (the invoke pipeline records once, on the failure path)."""
    from stitch_backend.domains.ai_proxy.litellm_streaming import (
        UpstreamErrorFrameError,
    )

    lines = ['data: {"error":{"message":"denied","type":"auth_error"}}']
    collected, raised, recorded = await _run_guard_stream(lines)

    assert collected == []
    assert isinstance(raised, UpstreamErrorFrameError)
    assert recorded == []


async def test_content_stream_without_error_frames_passes_through():
    lines = [
        'data: {"choices":[{"delta":{"content":"a"}}]}',
        'data: {"choices":[{"delta":{"content":"b"}}]}',
        "data: [DONE]",
    ]
    collected, raised, recorded = await _run_guard_stream(lines)

    assert collected == lines
    assert raised is None
    assert recorded == []


async def test_unclassifiable_error_frame_falls_back_to_model_scope():
    """A frame the adapter cannot classify must not vanish into the
    ``unknown`` no-op — it marks the model pair, nothing else."""

    from stitch_backend.domains.ai_proxy.litellm_executor import LiteLLMExecutor

    recorded: list[dict[str, Any]] = []

    class _SpyEngine:
        async def record_result(self, session, **kwargs):
            recorded.append(kwargs)

    class _UnknownAdapter:
        def classify_error(self, exc: BaseException, **kwargs: Any) -> Any:
            return ClassifiedError(category="unknown")

    routing_result = SimpleNamespace(
        credential=SimpleNamespace(id="cred-1", account_group=None),
        endpoint=SimpleNamespace(id="ep-1"),
        upstream_model=SimpleNamespace(id="um-1", upstream_model_id="m-1"),
        adapter=_UnknownAdapter(),
        secret="sk-test",
        probe_lease=None,
    )
    executor = LiteLLMExecutor.__new__(LiteLLMExecutor)
    executor._routing_engine = _SpyEngine()  # type: ignore[attr-defined]

    async def _stream():
        yield 'data: {"choices":[{"delta":{"content":"x"}}]}'
        yield 'data: {"error":{"message":"weird","type":"mystery"}}'

    with pytest.raises(Exception):
        async for _line in executor._guard_stream(_stream(), routing_result):
            pass

    assert recorded
    classified = recorded[0]["error"]
    assert classified.category != "unknown"
    assert classified.is_model_specific is True


# ═══════════════════════════════════════════════════════════════════════════
# Live-traffic failures carry the real http_status into record_result
# ═══════════════════════════════════════════════════════════════════════════


def _http_status_error(status: int, body: str) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://api.test.com/v1/chat/completions")
    response = httpx.Response(status, request=request, content=body.encode())
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_http_status_extracted_from_httpx_errors():
    from stitch_backend.domains.ai_proxy.litellm_invoke_pipeline import (
        _http_status_from_exc,
    )

    assert _http_status_from_exc(_http_status_error(503, "{}")) == 503
    assert _http_status_from_exc(_http_status_error(401, "{}")) == 401
    assert _http_status_from_exc(RuntimeError("no response")) is None
    assert _http_status_from_exc(ValueError("x")) is None


async def test_transient_503_entitlement_stays_temporary_not_denied(db_session):
    """record_result already knows 5xx+entitlement => transient; this pins the
    contract the live path relies on once it passes the real status."""
    endpoint, cred, upstream, _pub, _target = await _seed_route(db_session)
    engine = RoutingEngine()
    error = ClassifiedError(
        category="model_access_denied",
        is_model_specific=True,
        error_code="token_model_not_allowed",
    )

    await engine.record_result(
        db_session,
        cred.id,
        endpoint.id,
        error=error,
        http_status=503,
        upstream_model_id=upstream.id,
    )
    await db_session.commit()

    access = (
        await CredentialModelAccessService(db_session).list_access(cred.id, upstream.id)
    )[0]
    assert access.status == "temporarily_unavailable"
    assert access.last_error == "upstream_unavailable"


# ═══════════════════════════════════════════════════════════════════════════
# Identity: one canonicalizer, manual_deny excluded from auto-grouping
# ═══════════════════════════════════════════════════════════════════════════


def test_model_health_canonical_matches_catalog_identity():
    from stitch_backend.domains.ai_gateway.commands.model_health import _canonical
    from stitch_backend.domains.ai_gateway.model_identity import canonical_model_key

    for raw in (
        "zai-org/GLM-5.3",
        "qwen3.8-27b:free",
        "reformboss/deepseek-ai/DeepSeek-V4.1-Flash",
        "vendor/qwen2.8-instruct",
        "vendor/qwen2.8-2024-07-18",
    ):
        assert _canonical(raw) == canonical_model_key(raw), raw


async def test_auto_group_ignores_manual_deny_upstreams(db_session):
    """A model an operator explicitly denied must not be folded into an
    auto-created public model by a second endpoint carrying it."""
    from stitch_backend.domains.ai_gateway.model_catalog_service import (
        ModelIdentityService,
    )

    ep_svc = ProviderEndpointService(db_session)
    ep_a = await ep_svc.create_endpoint(
        name="A", adapter_type="openai_compatible", base_url="https://a.test/v1",
    )
    ep_b = await ep_svc.create_endpoint(
        name="B", adapter_type="openai_compatible", base_url="https://b.test/v1",
    )
    up_svc = UpstreamModelService(db_session)
    m_a = await up_svc.upsert_model(ep_a.id, "acme/x-9", capabilities={})
    m_b = await up_svc.upsert_model(ep_b.id, "acme/x-9", capabilities={})
    m_a.selection_source = "manual_deny"
    await db_session.commit()

    grouped = await ModelIdentityService(db_session)._load_groupable_models()
    assert all(m.id != m_a.id for m, _e in grouped)
    assert any(m.id == m_b.id for m, _e in grouped)


def test_upstream_error_frame_error_shape_preserved():
    from stitch_backend.domains.ai_proxy.litellm_streaming import (
        UpstreamErrorFrameError,
    )

    frame = 'data: {"error":{"message":"x"}}'
    exc = UpstreamErrorFrameError(frame)
    assert exc.frame == frame
    assert json.loads(exc.frame[len("data:"):])["error"]["message"] == "x"


# ═══════════════════════════════════════════════════════════════════════════
# Model-level liveness memory: a dying upstream must lose to lower-priority
# live upstreams, never burn a paid attempt per credential, and never become
# a hard exclusion (last-resort traffic still flows).
# ═══════════════════════════════════════════════════════════════════════════


async def _seed_two_upstreams(db_session):
    """One public model backed by two upstreams on one endpoint:
    X at priority 1 (preferred), Y at priority 10 (fallback).  Both pairs
    ``available`` on two credentials."""
    import stitch_backend.domains.ai_gateway.adapters  # noqa: F401 - registration

    endpoint = await ProviderEndpointService(db_session).create_endpoint(
        name="Test",
        adapter_type="openai_compatible",
        base_url="https://api.test.com/v1",
    )
    cred_svc = CredentialService(db_session)
    cred_a = await cred_svc.create_credential(endpoint.id, "key-a", "api_key", "sk-a")
    cred_b = await cred_svc.create_credential(endpoint.id, "key-b", "api_key", "sk-b")
    up_svc = UpstreamModelService(db_session)
    upstream_x = await up_svc.upsert_model(endpoint.id, "x-1", capabilities={})
    upstream_y = await up_svc.upsert_model(endpoint.id, "y-1", capabilities={})
    access = CredentialModelAccessService(db_session)
    for cred in (cred_a, cred_b):
        for upstream in (upstream_x, upstream_y):
            await access.upsert_access(cred.id, upstream.id, status="available")
    pub = await PublicModelService(db_session).create_public_model(
        "vision-best", display_name="vision-best",
    )
    target_svc = RouteTargetService(db_session)
    await target_svc.create_target(pub.id, upstream_x.id, priority=1)
    await target_svc.create_target(pub.id, upstream_y.id, priority=10)
    await db_session.commit()
    return endpoint, (cred_a, cred_b), upstream_x, upstream_y, pub


async def _route_upstream_order(db_session) -> list[str]:
    results = await RoutingEngine().route(
        db_session,
        routing_engine.GatewayRequest(
            model="vision-best",
            messages=[{"role": "user", "content": "hi"}],
        ),
    )
    return [r.upstream_model.id for r in results]


async def test_model_not_found_demotes_upstream_across_priority(db_session):
    """A hard model-gone verdict is model-level evidence: the dead upstream
    must sort below lower-priority live upstreams instead of being paid a
    failed attempt per credential."""
    endpoint, (cred_a, _cred_b), upstream_x, upstream_y, _pub = (
        await _seed_two_upstreams(db_session)
    )

    assert (await _route_upstream_order(db_session))[0] == upstream_x.id

    engine = RoutingEngine()
    await engine.record_result(
        db_session,
        cred_a.id,
        endpoint.id,
        error=ClassifiedError(
            category="model_not_found", is_model_specific=True,
        ),
        http_status=404,
        upstream_model_id=upstream_x.id,
    )
    await db_session.commit()

    order = await _route_upstream_order(db_session)
    assert order[0] == upstream_y.id
    assert upstream_x.id in order  # demoted, not excluded


async def test_model_demotion_is_soft_not_exclusion(db_session):
    """When the demoted upstream is the only one, traffic still flows — death
    memory reorders, it never blackholes a public model."""
    endpoint, cred, upstream, _pub, _target = await _seed_route(db_session)
    import stitch_backend.domains.ai_gateway.adapters  # noqa: F401

    model_liveness.model_liveness_tracker.note_dead(upstream.id)

    results = await RoutingEngine().route(
        db_session,
        routing_engine.GatewayRequest(
            model="vision-best",
            messages=[{"role": "user", "content": "hi"}],
        ),
    )
    assert [r.upstream_model.id for r in results] == [upstream.id]


async def test_success_clears_model_demotion(db_session):
    """Positive live evidence on the upstream lifts the demotion — the
    tracker is memory, not a sentence."""
    endpoint, (cred_a, _cred_b), upstream_x, upstream_y, _pub = (
        await _seed_two_upstreams(db_session)
    )
    engine = RoutingEngine()
    dead = ClassifiedError(category="model_not_found", is_model_specific=True)
    await engine.record_result(
        db_session, cred_a.id, endpoint.id,
        error=dead, http_status=404, upstream_model_id=upstream_x.id,
    )
    assert (await _route_upstream_order(db_session))[0] == upstream_y.id

    await engine.record_result(
        db_session, cred_a.id, endpoint.id,
        error=None, http_status=None, upstream_model_id=upstream_x.id,
    )
    assert (await _route_upstream_order(db_session))[0] == upstream_x.id


async def test_entitlement_failure_does_not_demote_upstream(db_session):
    """``model_access_denied`` is per-(credential, model) evidence — one
    denied key must not demote the model for keys that may still serve it."""
    endpoint, (cred_a, _cred_b), upstream_x, _upstream_y, _pub = (
        await _seed_two_upstreams(db_session)
    )
    engine = RoutingEngine()
    await engine.record_result(
        db_session, cred_a.id, endpoint.id,
        error=ClassifiedError(
            category="model_access_denied",
            is_model_specific=True,
            error_code="token_model_not_allowed",
        ),
        http_status=403,
        upstream_model_id=upstream_x.id,
    )
    await db_session.commit()

    assert not model_liveness.model_liveness_tracker.is_demoted(upstream_x.id)
    # cred_b still serves X: the bucket stays first by priority.
    assert (await _route_upstream_order(db_session))[0] == upstream_x.id


def test_model_liveness_tracker_ttl_and_threshold():
    tracker = model_liveness.ModelLivenessTracker()

    tracker.note_failure("m1", now=1000.0)
    assert not tracker.is_demoted("m1", now=1000.0)
    tracker.note_failure("m1", now=1001.0)
    assert tracker.is_demoted("m1", now=1001.0)

    tracker.note_dead("m2", now=1000.0)
    assert tracker.is_demoted("m2", now=1000.0)
    ttl = model_liveness._DEMOTE_TTL_SECONDS
    assert tracker.is_demoted("m2", now=1000.0 + ttl - 1)
    assert not tracker.is_demoted("m2", now=1000.0 + ttl + 1)

    tracker.note_dead("m3", now=1000.0)
    tracker.note_success("m3", now=1001.0)
    assert not tracker.is_demoted("m3", now=1001.0)


def test_model_liveness_failure_window_expires():
    """Failures outside the demotion window must not count — sparse noise
    must not pin a model down forever."""
    tracker = model_liveness.ModelLivenessTracker()
    window = model_liveness._DEMOTE_WINDOW_SECONDS
    tracker.note_failure("m1", now=1000.0)
    tracker.note_failure("m1", now=1000.0 + window + 1)
    assert not tracker.is_demoted("m1", now=1000.0 + window + 1)


# ═══════════════════════════════════════════════════════════════════════════
# Routing miss nudges the probe loop — recovery is not parked on the
# periodic interval while requests keep failing.
# ═══════════════════════════════════════════════════════════════════════════


async def test_routing_miss_nudges_probe_worker(db_session, monkeypatch):
    endpoint, cred, upstream, _pub, _target = await _seed_route(db_session)
    access = (
        await CredentialModelAccessService(db_session).list_access(cred.id, upstream.id)
    )[0]
    access.status = "denied"
    await db_session.commit()

    from stitch_backend.domains.ai_gateway.probe_worker import ProbeWorker

    calls = []
    monkeypatch.setattr(
        ProbeWorker, "request_pass", classmethod(lambda cls: calls.append(1)),
    )
    with pytest.raises(routing_engine.RoutingError):
        await RoutingEngine().route(
            db_session,
            routing_engine.GatewayRequest(
                model="vision-best",
                messages=[{"role": "user", "content": "hi"}],
            ),
        )
    assert calls == [1]


def test_probe_worker_nudge_is_rate_limited(monkeypatch):
    """Sustained misses must not spin the loop back-to-back — the nudge is
    bounded by the min-interval guard."""
    import asyncio
    import time

    from stitch_backend.domains.ai_gateway.probe_worker import ProbeWorker

    event = asyncio.Event()
    monkeypatch.setattr(ProbeWorker, "_task", object())
    monkeypatch.setattr(ProbeWorker, "_nudge_event", event)
    monkeypatch.setattr(ProbeWorker, "_last_pass_monotonic", 0.0)
    ProbeWorker.request_pass()
    assert event.is_set()

    event.clear()
    monkeypatch.setattr(
        ProbeWorker, "_last_pass_monotonic", time.monotonic(),
    )
    ProbeWorker.request_pass()
    assert not event.is_set()
