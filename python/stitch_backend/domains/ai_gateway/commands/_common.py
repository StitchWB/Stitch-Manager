"""Owner-isolation helpers (mirrors domains/accounts & email_inbox)."""

from __future__ import annotations

from sqlalchemy import false, or_

from stitch_backend.domains.ai_gateway.ownership import owner_uid_for_create


def _caller_uid(params: dict) -> int | None:
    """Extract the caller's user ID (None when auth disabled / desktop)."""
    return params.get("_caller_user_id")


def _caller_role(params: dict) -> str | None:
    """Extract the caller's role (None when no caller context is present)."""
    return params.get("_caller_role")


def _has_mutation_identity_context(params: dict) -> bool:
    """True when the invocation carries an authenticated/attributed caller.

    Direct local invocations (tests, in-process operator tooling) often carry
    no ``_caller_*`` keys at all — that is the legacy single-operator path.
    MCP/CLI invocations are explicitly attributed (``agent`` role) and HTTP
    calls always carry dispatcher-resolved identity keys.  The values may be
    None for a web guest, so key presence — not value presence — is what
    distinguishes an attributed remote caller from the legacy in-process
    operator path.
    """
    return "_caller_user_id" in params or "_caller_role" in params


def mutation_scope_allows(params: dict) -> bool:
    """True when the caller may mutate rows beyond strictly their own.

    Covers the privileged mutation scopes: app admin, auth-disabled legacy
    desktop, and the no-identity local-operator path.  Authenticated
    non-admin users do NOT qualify — visibility of shared (NULL-owner) rows
    must never imply mutation authority over them.
    """
    from stitch_backend.config import get_settings

    if not get_settings().auth_enabled:
        return True
    if _caller_role(params) == "admin":
        return True
    return not _has_mutation_identity_context(params)


def _mutation_filter(model, params: dict):
    """WHERE clause for mutation operations — stricter than visibility.

    ``_owner_filter`` expresses *visibility* (own + instance-shared rows).
    Using it for update/delete/rotate let any authenticated user mutate
    shared NULL-owner rows — including retargeting an endpoint URL, which
    silently redirects every credential resolve to an attacker host.

    Mutation scope is instead:

    - privileged callers (see :func:`mutation_scope_allows`) — own + shared,
      same as visibility (NULL-owner rows are operator/admin state);
    - authenticated non-admin users — strictly their own rows.  Foreign
      private rows stay invisible (as before) and shared rows become
      read-only/use-only.
    """
    if mutation_scope_allows(params):
        return _owner_filter(model, _caller_uid(params))
    uid = _caller_uid(params)
    if uid is None:
        # An attributed caller without a user id (notably the MCP agent
        # identity) must not match anything.  ``owner_id == None`` would
        # compile to ``IS NULL`` and accidentally make shared rows mutable.
        return false()
    return model.owner_id == uid


def _owner_uid_for_create(params: dict) -> int | None:
    """Owner to stamp on a newly created gateway row (see ownership module).

    In hosted mode an attributed caller without a user id (web guest or the
    uidless MCP/agent identity) must not be able to mint instance-shared
    NULL-owner rows.  Such rows would become visible to every user and would
    subsequently be operator/admin-only to correct, so creation fails closed
    instead of silently widening the trust boundary.
    """
    uid = _caller_uid(params)
    if uid is None and _has_mutation_identity_context(params):
        from stitch_backend.config import get_settings

        desktop_admin_guest = get_settings().desktop_mode and params.get("_caller_role") == "admin"
        if get_settings().auth_enabled and not desktop_admin_guest:
            raise PermissionError("Authenticated identity is required to create gateway resources")
    return owner_uid_for_create(uid)


def _owner_filter(model, uid: int | None):
    """WHERE clause: owner_id IS NULL OR owner_id = uid (legacy shared pool).

    P2.15 — divergence from ``PoolScope``: ``_owner_filter`` and
    ``PoolScope`` both express "caller sees own + instance-shared rows"
    but at different layers.  ``_owner_filter`` is a SQL WHERE clause
    applied to a single table in command handlers (CRUD scope).
    ``PoolScope`` is a runtime object passed to the routing engine
    (request-time routing scope).  They diverge in edge cases:
    ``PoolScope.include_instance_shared`` can be False (desktop →
    False would hide shared rows from routing), while
    ``_owner_filter`` always includes NULL-owner rows (CRUD always
    shows shared rows).  This is intentional: CRUD visibility ≠
    routing eligibility.

    ── Divergence from ``accounts.AccountService._check_ownership``
    (intentional) ──

    The accounts domain's ``_check_ownership`` is *desktop-permissive*:
    ``caller_uid`` None means "no auth, allow everything" (single-trusted-
    user desktop model).  This ``_owner_filter`` takes the opposite
    stance: ``uid`` None matches *shared rows only* (``owner_id IS
    NULL``), hiding user-owned rows from unauthenticated callers.  Both
    postures are intentional legacy-compat decisions — do NOT "align"
    them without a migration plan (see the counterpart docstring on
    ``AccountService._check_ownership``).
    """
    return or_(model.owner_id.is_(None), model.owner_id == uid)
