"""One-time, idempotent backfill of ``ai_gateway_*`` tables from legacy sources.

This module is purely ADDITIVE: it never deletes or mutates rows in the
legacy tables (``ai_proxy_accounts``, ``ai_proxy_settings`` / the per-provider
``*_api_keys`` rows within it, or ``custom_providers_v1``). It only reads from
them and creates/looks-up rows in the new ``ai_gateway_*`` tables so a future
stage can gradually switch reads over to the unified schema.

Legacy sources migrated in this pass:

1. ``ai_proxy_accounts`` (via ``AiProxyAccountStore.get_accounts``) — one
   secret per account: ``apiKey`` > ``oauthToken`` > ``sessionToken``
   (first non-empty wins). Accounts with no usable secret are skipped.
   claude/anthropic accounts whose picked secret is an OAuth/session
   token are skipped too (``skipped_unsupported_auth``): those tokens
   authenticate against claude.ai, never the Anthropic Messages API.
2. ``ai_proxy_settings.<provider>_api_keys`` (via ``ApiKeysService.get_keys``)
   for every provider in ``PROVIDER_DB_KEYS`` — always ``auth_type="api_key"``.
3. ``custom_providers_v1`` (via ``get_custom_providers``) plus each custom
   provider's own key array (via ``ApiKeysService.get_keys_by_db_key``).

KNOWN SCOPE BOUNDARY — read before touching this file
-------------------------------------------------------
This migration intentionally does **not** populate ``UpstreamModel`` or
``CredentialModelAccess``. None of the three legacy sources carry real
per-model granularity — they represent wildcard ``provider/*`` deployments
today, so there is no
static data here from which to derive genuine upstream model IDs. Fabricating
placeholder ``UpstreamModel`` rows from guesses would poison the catalog with
data that was never actually verified against a live endpoint. Populating
those tables requires live discovery via an adapter's ``list_models`` (or
equivalent probe) — that is a separate, future action, not a data migration,
and is explicitly out of scope for this pass.

Endpoint idempotency
---------------------
Rather than depend on a specific lookup-helper name on ``ProviderEndpointService``
(which may not match exactly once the parallel CRUD-layer agent's work lands),
this migration queries ``ProviderEndpoint`` directly via SQLAlchemy
``select(...).where(name=..., base_url=...)`` before creating a new row. This
keeps the migration decoupled from a helper method signature that isn't
guaranteed yet.

Credential idempotency is delegated to ``CredentialService.create_credential``,
which is documented (per the cross-agent contract) to dedupe by fingerprint
(sha256 of endpoint_id + secret) and return the existing row rather than
create a duplicate. This migration does NOT reimplement that logic inline.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from stitch_backend.domains.ai_gateway.models import Credential, ProviderEndpoint
from stitch_backend.domains.ai_gateway.service import (
    CredentialService,
    UpstreamModelService,  # noqa: F401  (imported per contract; not used in this pass — see docstring)
    compute_fingerprint,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# Adapter tag applied to every endpoint created by this migration pass. None
# of the legacy sources have protocol-specific adapters yet; the existing
# native gateway already treats everything as OpenAI-shaped, so this is an
# accurate reflection of current behavior, not a simplification.
_ADAPTER_TYPE = "openai_compatible"

# Providers whose default endpoint is the Anthropic Messages API — only api_key secrets are valid there.
_ANTHROPIC_API_PROVIDERS = frozenset({"claude", "anthropic"})


def _account_skip_reason(account: dict[str, Any]) -> str | None:
    """Why the migrator would skip this legacy account, else ``None``.

    Single source of truth for the source-1 pre-filters — shared by
    ``_migrate_ai_proxy_accounts`` (which counts the skip reasons it tracks)
    and ``preview_legacy_credentials`` (which must not drift from them).
    Reason strings match the migrator's counter keys where it counts them.
    """
    # Skip disabled accounts — don't migrate revoked/disabled keys as enabled credentials.
    if not account.get("enabled", True):
        return "disabled"
    secret, auth_type = _pick_account_secret(account)
    if not secret:
        return "no_secret"
    provider = str(account.get("provider") or "").strip()
    if not provider:
        return "no_provider"
    # Claude OAuth/session tokens only work against claude.ai, never the Anthropic Messages API.
    if provider in _ANTHROPIC_API_PROVIDERS and auth_type != "api_key":
        return "skipped_unsupported_auth"
    # Unmapped providers are skipped — a fabricated placeholder URL can never route.
    if _default_base_url_for(provider) is None:
        return "skipped_unknown_base_url"
    return None


def _api_key_skip_reason(key_info: dict[str, Any], fallback_base_url: str | None) -> str | None:
    """Why the migrator would skip this stored API key, else ``None``.

    Shared by sources 2 and 3 (``*_api_keys`` rows and per-key rows of
    ``custom_providers_v1``) and by ``preview_legacy_credentials``.
    ``fallback_base_url`` is the provider-level URL the migrator resolves
    when the key carries no ``baseUrl`` of its own.
    """
    if not key_info.get("apiKey"):
        return "no_secret"
    if not (key_info.get("baseUrl") or fallback_base_url):
        return "skipped_unknown_base_url"
    return None


async def migrate_legacy_credentials(session: AsyncSession) -> dict[str, Any]:
    """Backfill ``ai_gateway_provider_endpoints`` / ``credentials`` /
    ``credential_secrets`` from the three legacy credential sources.

    Read-only against legacy tables. Safe to call multiple times — re-running
    only increases the "existing"/"deduped" counters, it never creates
    duplicate endpoints or credentials.

    Does NOT touch ``UpstreamModel`` or ``CredentialModelAccess`` — see the
    module docstring's "KNOWN SCOPE BOUNDARY" section for why.

    Returns a dict of counters, e.g.::

        {
            "endpoints_created": 3,
            "endpoints_existing": 1,
            "credentials_created": 12,
            "credentials_existing_deduped": 2,
            "skipped_unknown_base_url": 1,
            "skipped_unsupported_auth": 1,
            "sources_scanned": {
                "ai_proxy_accounts": 5,
                "api_keys": 8,
                "custom_providers": 2,
            },
        }
    """
    counters: dict[str, Any] = {
        "endpoints_created": 0,
        "endpoints_existing": 0,
        "credentials_created": 0,
        "credentials_existing_deduped": 0,
        "skipped_unknown_base_url": 0,
        "skipped_unsupported_auth": 0,
        "sources_scanned": {
            "ai_proxy_accounts": 0,
            "api_keys": 0,
            "custom_providers": 0,
        },
    }

    credential_service = CredentialService(session)

    await _migrate_ai_proxy_accounts(session, credential_service, counters)
    await _migrate_api_keys(session, credential_service, counters)
    await _migrate_custom_providers(session, credential_service, counters)

    from stitch_backend.domains.ai_gateway.routing_engine import (
        invalidate_resolve_caches,
    )

    invalidate_resolve_caches()
    return counters


async def preview_legacy_credentials(session: AsyncSession) -> dict[str, int]:
    """Count migratable rows in the three legacy sources — read-only.

    Applies the same pre-filters the migrator uses (via the shared
    ``_account_skip_reason`` / ``_api_key_skip_reason`` helpers — enabled
    account, usable secret, resolvable provider, supported auth type,
    resolvable base_url) so the UI banner matches what a real run would
    import.  ``custom_providers`` counts migratable *keys*, not providers
    (matching the migrator's per-key endpoint resolution).
    """
    from stitch_backend.domains.ai_proxy.service import AiProxyAccountStore
    from stitch_backend.domains.api_keys.custom_providers import (
        custom_provider_db_key,
        get_custom_providers,
    )
    from stitch_backend.domains.api_keys.schemas import PROVIDER_DB_KEYS
    from stitch_backend.domains.api_keys.service import ApiKeysService

    accounts = await AiProxyAccountStore.get_accounts(session)
    migratable_accounts = sum(1 for account in accounts if _account_skip_reason(account) is None)

    svc = ApiKeysService(session)
    api_key_count = 0
    for provider in PROVIDER_DB_KEYS:
        api_key_count += sum(
            1
            for k in await svc.get_keys(provider)
            if _api_key_skip_reason(k, _default_base_url_for(provider)) is None
        )

    custom_provider_count = 0
    for custom_provider in await get_custom_providers(session):
        keys = await svc.get_keys_by_db_key(custom_provider_db_key(custom_provider.id))
        custom_provider_count += sum(
            1 for k in keys if _api_key_skip_reason(k, custom_provider.base_url) is None
        )

    return {
        "ai_proxy_accounts": migratable_accounts,
        "api_keys": api_key_count,
        "custom_providers": custom_provider_count,
        "total": migratable_accounts + api_key_count + custom_provider_count,
    }


# ── Source 1: ai_proxy_accounts ─────────────────────────────────────────────


async def _migrate_ai_proxy_accounts(
    session: AsyncSession,
    credential_service: CredentialService,
    counters: dict[str, Any],
) -> None:
    from stitch_backend.domains.ai_proxy.service import AiProxyAccountStore

    accounts = await AiProxyAccountStore.get_accounts(session)
    counters["sources_scanned"]["ai_proxy_accounts"] = len(accounts)

    for account in accounts:
        reason = _account_skip_reason(account)
        if reason is not None:
            if reason in counters:
                counters[reason] += 1
            continue

        secret, auth_type = _pick_account_secret(account)
        provider = str(account.get("provider") or "").strip()
        base_url = _default_base_url_for(provider)
        if not secret or not base_url:
            continue  # unreachable — _account_skip_reason already filtered
        endpoint = await _get_or_create_endpoint(
            session,
            name=_display_name_for(provider),
            base_url=base_url,
            counters=counters,
        )

        name = account.get("name") or ""
        await _create_credential_tracked(
            session,
            credential_service,
            counters,
            provider_endpoint_id=endpoint.id,
            label=f"migrated from ai_proxy_accounts: {name}",
            auth_type=auth_type,
            secret=secret,
        )


def _pick_account_secret(account: dict[str, Any]) -> tuple[str | None, str]:
    """First non-empty of apiKey > oauthToken > sessionToken wins."""
    api_key = account.get("apiKey")
    if api_key:
        return api_key, "api_key"
    oauth_token = account.get("oauthToken")
    if oauth_token:
        return oauth_token, "oauth"
    session_token = account.get("sessionToken")
    if session_token:
        return session_token, "session"
    return None, ""


# ── Source 2: ai_proxy_settings.*_api_keys ──────────────────────────────────


async def _migrate_api_keys(
    session: AsyncSession,
    credential_service: CredentialService,
    counters: dict[str, Any],
) -> None:
    from stitch_backend.domains.api_keys.schemas import PROVIDER_DB_KEYS
    from stitch_backend.domains.api_keys.service import ApiKeysService

    svc = ApiKeysService(session)
    scanned = 0

    for provider in PROVIDER_DB_KEYS:
        keys = await svc.get_keys(provider)
        scanned += len(keys)

        for key_info in keys:
            reason = _api_key_skip_reason(key_info, _default_base_url_for(provider))
            if reason is not None:
                if reason in counters:
                    counters[reason] += 1
                continue

            secret = key_info.get("apiKey")
            base_url = key_info.get("baseUrl") or _default_base_url_for(provider)
            if not secret or not base_url:
                continue  # unreachable — _api_key_skip_reason already filtered
            endpoint = await _get_or_create_endpoint(
                session,
                name=_display_name_for(provider),
                base_url=base_url,
                counters=counters,
            )

            await _create_credential_tracked(
                session,
                credential_service,
                counters,
                provider_endpoint_id=endpoint.id,
                label=f"migrated from api_keys: {provider}",
                auth_type="api_key",
                secret=secret,
            )

    counters["sources_scanned"]["api_keys"] = scanned


# ── Source 3: custom_providers_v1 ───────────────────────────────────────────


async def _migrate_custom_providers(
    session: AsyncSession,
    credential_service: CredentialService,
    counters: dict[str, Any],
) -> None:
    from stitch_backend.domains.api_keys.custom_providers import (
        custom_provider_db_key,
        get_custom_providers,
    )
    from stitch_backend.domains.api_keys.service import ApiKeysService

    providers = await get_custom_providers(session)
    counters["sources_scanned"]["custom_providers"] = len(providers)

    svc = ApiKeysService(session)

    for provider in providers:
        db_key = custom_provider_db_key(provider.id)
        keys = await svc.get_keys_by_db_key(db_key)

        for key_info in keys:
            # Each key may have a different baseUrl — resolve per-key
            # to avoid collapsing distinct endpoints into one.
            reason = _api_key_skip_reason(key_info, provider.base_url)
            if reason is not None:
                if reason in counters:
                    counters[reason] += 1
                continue

            secret = key_info.get("apiKey")
            base_url = key_info.get("baseUrl") or provider.base_url
            if not secret or not base_url:
                continue  # unreachable — _api_key_skip_reason already filtered
            endpoint = await _get_or_create_endpoint(
                session,
                name=provider.name,
                base_url=base_url,
                counters=counters,
            )

            await _create_credential_tracked(
                session,
                credential_service,
                counters,
                provider_endpoint_id=endpoint.id,
                label=f"migrated from custom_providers: {provider.name}",
                auth_type="api_key",
                secret=secret,
            )


# ── Shared helpers ───────────────────────────────────────────────────────────


def _display_name_for(provider: str) -> str:
    """User-facing endpoint name for a built-in provider id."""
    return provider.replace("_", " ").strip().title() or provider


# Unmapped providers are SKIPPED — a fabricated placeholder URL can never route.
_PROVIDER_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com",
    "antigravity": "https://api.openai.com",
    "fireworks": "https://api.fireworks.ai/inference",
    "dashscope": "https://dashscope.aliyuncs.com/compatible-mode",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "anthropic": "https://api.anthropic.com",
    "claude": "https://api.anthropic.com",
}


def _default_base_url_for(provider: str) -> str | None:
    """Resolve the default base URL for a built-in provider.

    Returns ``None`` for providers with no known URL — callers must skip
    them rather than create a fabricated endpoint.
    """
    return _PROVIDER_BASE_URLS.get(provider)


async def _get_or_create_endpoint(
    session: AsyncSession,
    *,
    name: str,
    base_url: str,
    counters: dict[str, Any],
) -> ProviderEndpoint:
    """Defensive idempotent lookup-or-create for ``ProviderEndpoint``.

    Queries directly via SQLAlchemy rather than a service helper method,
    since this migration cannot depend on an exact helper name/signature
    existing on ``ProviderEndpointService`` yet.
    """
    result = await session.execute(
        select(ProviderEndpoint).where(
            ProviderEndpoint.name == name,
            ProviderEndpoint.base_url == base_url,
        )
    )
    existing = result.scalar_one_or_none()
    if existing is not None:
        counters["endpoints_existing"] += 1
        return existing

    endpoint = ProviderEndpoint(
        name=name,
        adapter_type=_ADAPTER_TYPE,
        base_url=base_url,
        enabled=True,
    )
    session.add(endpoint)
    await session.flush()  # assign PK without committing the outer transaction
    counters["endpoints_created"] += 1
    return endpoint


async def _create_credential_tracked(
    session: AsyncSession,
    credential_service: CredentialService,
    counters: dict[str, Any],
    *,
    provider_endpoint_id: str,
    label: str,
    auth_type: str,
    secret: str,
) -> None:
    """Call ``CredentialService.create_credential`` and bucket the result
    into "created" vs "existing_deduped".

    ``create_credential`` is documented to be idempotent by fingerprint and
    return the *existing* row on a repeat call rather than raise or duplicate.
    To report accurate counters without requiring the service to expose any
    extra "was_created" signal beyond the documented contract, we do a cheap
    pre-check directly against the ``ai_gateway_credentials`` table for a row
    with the fingerprint ``compute_fingerprint`` produces (the same helper
    ``create_credential`` itself uses internally) — the same defensive-query
    pattern used for ``ProviderEndpoint`` idempotency above. The actual
    create/dedup decision always happens inside the real service call; this
    pre-check is purely for bookkeeping.
    """
    fingerprint = compute_fingerprint(provider_endpoint_id, secret)
    result = await session.execute(
        select(Credential.id).where(Credential.fingerprint == fingerprint)
    )
    existed_before = result.scalar_one_or_none() is not None

    await credential_service.create_credential(
        provider_endpoint_id=provider_endpoint_id,
        label=label,
        auth_type=auth_type,
        secret=secret,
    )

    if existed_before:
        counters["credentials_existing_deduped"] += 1
    else:
        counters["credentials_created"] += 1
