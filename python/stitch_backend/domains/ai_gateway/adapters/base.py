"""``ProviderAdapter`` protocol + shared result types + adapter registry.

This module defines the seam between the (future) routing/health engine and
the concrete per-protocol implementations in this subpackage. The engine
only ever talks to a ``ProviderAdapter`` — it never knows whether the
underlying protocol is OpenAI-compatible, Anthropic, Gemini, or Kiro.

Follows the ``typing.Protocol`` style already used in this codebase for
``CompletionRouter`` (see
``domains/ai_proxy/litellm_executor.py::CompletionRouter``): a structural
interface with no base class to inherit from, so any object with matching
async method signatures satisfies it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from datetime import datetime

# ═══════════════════════════════════════════════════════════════════════════
# Shared result types
# ═══════════════════════════════════════════════════════════════════════════


@dataclass
class ModelMetadata:
    """A discovered model id plus capability hints the provider exposed.

    ``capabilities`` uses the canonical keys ``reconcile_contract`` reads
    (``supports_vision``, ``supports_function_calling``, ``supports_streaming``,
    ``max_input_tokens``).  An empty dict means the provider exposed nothing —
    callers must not treat that as "no capabilities".
    """

    id: str
    capabilities: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProbeResult:
    """Outcome of a health-check probe against one credential.

    Internal-only type — never serialized across the wire directly, so a
    plain dataclass (not Pydantic) is preferable here.
    """

    success: bool
    latency_ms: float
    models: list[str] | None = None
    model_metadata: list[ModelMetadata] | None = None
    http_status: int | None = None
    error: str | None = None
    error_body: str | None = None
    """Redacted response body of a failed probe, so the caller can classify by
    the vendor's machine-readable error code instead of the bare status."""


class ModelListError(RuntimeError):
    """``list_models_detailed`` failure carrying the raw :class:`ProbeResult`
    so callers can classify instead of re-parsing a message string."""

    def __init__(self, result: ProbeResult) -> None:
        super().__init__(result.error or f"HTTP {result.http_status}")
        self.result = result


@dataclass
class ClassifiedError:
    """Normalized classification of a failure raised during a provider call.

    Consumed by the (future) routing engine and by
    ``Credential.runtime_status`` transitions — a fixed vocabulary so the
    engine never needs to know about provider-specific exception types or
    HTTP status codes.
    """

    category: str
    """One of: auth_failed | rate_limited | quota_exhausted | model_not_found |
    model_access_denied | transport_error | client_error | server_error | unknown."""

    retry_after_seconds: int | None = None
    """Parsed from a ``Retry-After`` response header, if present."""

    is_endpoint_wide: bool = False
    """True if the error suggests the WHOLE ENDPOINT is unhealthy (e.g.
    connection refused, 5xx) rather than just this one credential (e.g. a
    401/429 scoped to a single key)."""

    is_model_specific: bool = False

    retry_at: datetime | None = None
    """Absolute instant the credential may be retried, when the vendor states a
    reset time (e.g. a daily quota that reopens at local midnight).  Takes
    precedence over ``retry_after_seconds`` in the state machine."""

    scope: str = "key"
    """Reach of the failure: ``key`` | ``account`` | ``global`` | ``endpoint``."""

    outcome_confirmed: bool | None = None
    """``False`` when the vendor could not confirm whether the request ran, so a
    retry may double-charge.  ``None`` when the vendor says nothing."""

    error_code: str | None = None
    """Vendor error code, kept for logs and for the credential status reason."""

    gateway_attempts: int | None = None
    """Number of upstream attempts reported by the provider gateway."""


# ═══════════════════════════════════════════════════════════════════════════
# ProviderAdapter protocol
# ═══════════════════════════════════════════════════════════════════════════


@runtime_checkable
class ProviderAdapter(Protocol):
    """Structural interface every protocol adapter must satisfy.

    Adapters are stateless and take plain scalars/dicts — never ORM objects
    — so they can be unit tested without a database and reused regardless
    of how credentials end up being stored.
    """

    async def probe_credential(
        self,
        *,
        base_url: str,
        secret: str,
        default_headers: dict[str, str] | None = None,
        proxy_url: str | None = None,
    ) -> ProbeResult:
        """Health-check one credential against ``base_url``.

        Should be cheap and side-effect free (a discovery/list-models call
        is the conventional probe for OpenAI-compatible protocols).
        """
        ...

    async def list_models(
        self,
        *,
        base_url: str,
        secret: str,
        default_headers: dict[str, str] | None = None,
        proxy_url: str | None = None,
    ) -> list[str]:
        """Return the model IDs this credential can see on this endpoint."""
        ...

    async def list_models_detailed(
        self,
        *,
        base_url: str,
        secret: str,
        default_headers: dict[str, str] | None = None,
        proxy_url: str | None = None,
    ) -> list[ModelMetadata]:
        """Return model IDs plus capability metadata where the provider exposes it.

        Adapters whose wire protocol carries no per-model metadata may return
        :class:`ModelMetadata` entries with empty ``capabilities``.
        """
        ...

    async def invoke(
        self,
        *,
        base_url: str,
        secret: str,
        model: str,
        messages: list[dict[str, Any]],
        stream: bool = False,
        default_headers: dict[str, str] | None = None,
        proxy_url: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Perform the actual completion call.

        Provider-agnostic and low-level: returns whatever the underlying
        transport gives back (a parsed JSON dict for non-streaming, or an
        async-iterable/response object for streaming) — it is the caller's
        job to turn that into an SSE stream, a FastAPI response, etc. This
        adapter has no knowledge of FastAPI or Starlette.
        """
        ...

    async def invoke_responses(
        self,
        *,
        base_url: str,
        secret: str,
        model: str,
        input: Any,
        stream: bool = False,
        default_headers: dict[str, str] | None = None,
        proxy_url: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Invoke the Responses API (OpenAI-specific).

        Unlike ``invoke`` which sends ``messages``, this sends ``input``
        as the primary content field.
        """
        ...

    def classify_error(
        self,
        exc: BaseException,
        *,
        http_status: int | None = None,
        response_headers: dict[str, str] | None = None,
        response_body: str | None = None,
    ) -> ClassifiedError:
        """Map a raised exception / HTTP status into a ``ClassifiedError``."""
        ...


@dataclass(frozen=True)
class AdapterCapabilities:
    """What an adapter's wire protocol actually supports.

    Defaults describe a ConfigurableAdapter-shaped OpenAI-compatible adapter;
    registrations override per protocol. ``limitations`` are human-readable
    strings the UI may show verbatim.
    """

    adapter_type: str
    supports_none_auth: bool = False
    supports_chat: bool = True
    supports_responses: bool = False
    supports_model_discovery: bool = True
    limitations: tuple[str, ...] = ()


_ADAPTER_CAPABILITIES: dict[str, AdapterCapabilities] = {}


def register_adapter_capabilities(caps: AdapterCapabilities) -> None:
    _ADAPTER_CAPABILITIES[caps.adapter_type] = caps


def get_adapter_capabilities(adapter_type: str) -> AdapterCapabilities:
    """Capabilities for *adapter_type*; conservative default when unregistered."""
    return _ADAPTER_CAPABILITIES.get(
        adapter_type, AdapterCapabilities(adapter_type=adapter_type),
    )


def list_adapter_capabilities() -> list[AdapterCapabilities]:
    """One entry per registered adapter, in adapter registration order."""
    return [get_adapter_capabilities(t) for t in _ADAPTERS]


# ═══════════════════════════════════════════════════════════════════════════
# Registry
# ═══════════════════════════════════════════════════════════════════════════

_ADAPTERS: dict[str, ProviderAdapter] = {}


def register_adapter(adapter_type: str, adapter: ProviderAdapter) -> None:
    """Register a concrete adapter instance under ``adapter_type``.

    ``adapter_type`` matches ``ProviderEndpoint.adapter_type`` in
    ``domains/ai_gateway/models.py``.
    """
    _ADAPTERS[adapter_type] = adapter


def get_adapter(adapter_type: str) -> ProviderAdapter:
    """Look up a registered adapter by type.

    Raises:
        KeyError: if no adapter is registered for ``adapter_type``.
    """
    try:
        return _ADAPTERS[adapter_type]
    except KeyError:
        known = ", ".join(sorted(_ADAPTERS)) or "(none registered)"
        raise KeyError(
            f"No provider adapter registered for adapter_type={adapter_type!r}. "
            f"Known adapter types: {known}"
        ) from None
