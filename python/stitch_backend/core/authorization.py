"""Centralized authorization plane for registry commands.

The role-permission matrix (:mod:`stitch_backend.domains.auth.permissions`)
defines *who* may hold a ``section.*`` key; this module defines *which
commands* require which key, and enforces the binding in one place instead
of relying on per-handler ``ensure_permission`` calls.

Design rules (see the architecture audit, authorization-plane gap):

1. **Metadata resolution order.**  ``CommandMeta.required_permission`` (set
   at the registration site) wins; otherwise the centralized
   :data:`SECTION_ASSIGNMENTS` exact-name map applies; otherwise the command
   is unrestricted.  ``admin_only`` metadata is unchanged, independent, and
   strictly stronger — it is checked first.
2. **Conservative assignment.**  A command only receives a section binding
   when its functionality clearly belongs to that section's UI surface.
   Cross-section commands (accounts core, groups, auth/session bootstrap,
   host utilities, plugin control plane) are deliberately left unrestricted
   and documented in :data:`EXEMPTIONS` so the inventory test stays green
   without breaking product functionality.
3. **Enforcement semantics** (both the HTTP dispatcher and the shared
   CLI/MCP invoke layer):
     - auth disabled (single-trusted-user desktop) → always allowed;
     - ``admin`` caller → always allowed (hard rule, same as the matrix);
     - otherwise the role-permission matrix decides; missing key → 403 /
       ``PermissionDeniedError``.
   The check runs BEFORE security-guard queueing, so a caller who lacks the
   permission can never create approval noise for the command.
4. **Plugin namespaced commands** (``plugin.{id}.{cmd}``) are not registry
   entries.  :data:`PLUGIN_SECTION_MAP` binds the two service plugins with a
   clear section owner; unknown plugins are NOT blocked merely because no
   mapping exists.
5. The inventory contract (:mod:`python.tests.test_command_authorization`)
   fails when a *mutating* registry command has neither authorization
   metadata (``required_permission``/central assignment or ``admin_only``)
   nor a documented exemption here.  Read-only commands are out of scope
   for the inventory (they do not mutate state) but may still carry a
   section binding for defense in depth.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# ── Section assignments ───────────────────────────────────────────────────────
#
# Exact command-name sets per section key.  Names were inventoried against the
# live registry (bootstrap) and the owning domain modules; commentary per group
# documents the ownership rationale.

SECTION_ASSIGNMENTS: dict[str, frozenset[str]] = {
    # Registration / autoreg account-creation flows: the registration job
    # lifecycle commands plus the captcha-solver service whose only consumer
    # is the registration pipeline.  Ownership: domains/registration,
    # domains/turnstile_solver, autoreg bridge job commands.
    "section.autoreg": frozenset(
        {
            "auto_register",
            "cancel_registration",
            "check_python_autoreg",
            "clear_registration_jobs",
            "confirm_registration",
            "get_registration_job",
            "get_registration_jobs",
            "get_registration_progress",
            "get_registration_status",
            "registration_control",
            "start_registration",
            "start_registration_v2_command",
            "stop_registration",
            "start_python_autoreg_job",
            "start_bitbucket_autoreg_job",
            "start_fireworks_autoreg_job",
            "start_github_autoreg_job",
            "start_kiro_v2_autoreg_job",
            "start_openai_autoreg_job",
            "start_qoder_autoreg_job",
            "start_trae_autoreg_job",
            "start_v0_app_autoreg_job",
            "start_windsurf_autoreg_job",
            "toggle_fireworks_pause",
            "start_turnstile_solver",
            "stop_turnstile_solver",
            "get_turnstile_solver_status",
        }
    ),
    # AI hub: gateway control plane (credentials/endpoints/models/routes/
    # proxy keys), AI-proxy account + auth-flow surfaces, runtime AI
    # configuration (opencode/model-sync) and the kiro proxy service.
    # Ownership: domains/ai_gateway, domains/ai_proxy, domains/kiro_proxy,
    # domains/opencode_config — all rendered under the AiHub layout.
    "section.ai_hub": frozenset(
        {
            # ai_gateway control plane
            "clear_route_cache",
            "create_credential",
            "update_credential",
            "delete_credential",
            "rotate_credential_secret",
            "test_credential_connection",
            "create_provider_endpoint",
            "update_provider_endpoint",
            "delete_provider_endpoint",
            "discover_models_for_endpoint",
            "create_public_model",
            "update_public_model",
            "delete_public_model",
            "merge_public_models",
            "create_route_target",
            "update_route_target",
            "delete_route_target",
            "unmerge_route_target",
            "create_upstream_model",
            "update_upstream_model",
            "delete_upstream_model",
            "proxy_keys_create",
            "proxy_keys_list",
            "proxy_keys_revoke",
            "route_provider",
            "route_provider_with_fallback",
            "refresh_endpoint_models",
            "refresh_endpoint_quota",
            "save_connection",
            "set_enabled_models",
            "get_enabled_models",
            "get_provider_capabilities",
            "get_provider_model_mappings",
            "set_provider_model_mappings",
            "test_provider_connection",
            "get_routing_rules",
            "gateway_claim_legacy",
            "gateway_export_payload",
            "gateway_import_payload",
            "gateway_set_instance_shared",
            "migrate_ai_gateway_legacy_data",
            "legacy_migration_summary",
            "probe_endpoint",
            "import_opencode_providers",
            "upsert_credential_model_access",
            "delete_credential_model_access",
            # ai_proxy accounts + auth flows
            "authorize_kiro_account",
            "auto_import_ai_proxy_auth_files",
            "capture_web_session_cookies",
            "check_kiro_account",
            "check_fireworks_api_key_rust",
            "collect_zai_tokens",
            "configure_ai_proxy_ide",
            "create_ai_proxy_account",
            "update_ai_proxy_account",
            "delete_ai_proxy_account",
            "get_ai_proxy_accounts",
            "get_ai_proxy_ide_config_preview",
            "detect_ai_proxy_ides",
            "restore_ai_proxy_ide_config",
            "export_ai_proxy_accounts_payload",
            "import_ai_proxy_accounts_payload",
            "fetch_all_quotas_cmd",
            "fetch_kiro_account_quotas_cmd",
            "fetch_openai_account_quotas_cmd",
            "get_zai_token_count",
            "refresh_kiro_token",
            "scan_auth_files",
            "start_device_flow",
            "poll_device_flow",
            "open_device_flow_url",
            "provider_auth_flow_start",
            "provider_auth_flow_status",
            "provider_auth_flow_cancel",
            # kiro proxy service
            "kiro_proxy_status",
            "start_kiro_proxy",
            "stop_kiro_proxy",
            # runtime AI configuration (opencode / model sync)
            "model_sync_apply",
            "model_sync_catalog",
            "model_sync_opencode_credential_repair",
            "model_sync_preview",
            "model_sync_restore",
            "model_sync_status",
            "opencode_agent_assign",
            "opencode_config_restore",
            "opencode_models_reconcile",
            "opencode_provider_upsert",
        }
    ),
    # Automation: scheduler + composed-flow job surfaces.
    # Ownership: domains/scheduler, domains/composed_flows.
    "section.automation": frozenset(
        {
            "create_scheduled_task",
            "create_scheduled_task_from_template",
            "create_scheduler_template",
            "delete_scheduled_task",
            "update_scheduled_task",
            "toggle_scheduled_task",
            "execute_task_now",
            "start_scheduler",
            "stop_scheduler",
            "upsert_composed_flow",
            "delete_composed_flow",
            "mark_composed_flow_ran",
            "mcp_upsert_composed_flow",
            "mcp_list_composed_flows",
        }
    ),
    # Mail: inbox/mail-pool synchronization surfaces.
    # Ownership: domains/email, domains/icloud_email_pool,
    # domains/outlook_mailbox_pool, domains/email_counter.
    "section.mail": frozenset(
        {
            "generate_email",
            "test_imap_connection",
            "test_addyio_connection",
            "get_addyio_account",
            "get_addyio_domains",
            "get_addyio_recipients",
            "refresh_pool",
            "reload_pool",
            "get_pool_status",
            "poll_verification_link",
            "icloud_pool_authenticate",
            "icloud_pool_configure",
            "icloud_pool_delete_entry",
            "icloud_pool_fill",
            "icloud_pool_release_entry",
            "refresh_outlook_pool",
            "get_next_counter",
        }
    ),
    # TOTP: key lifecycle.  Group sharing of TOTP keys is groups-domain
    # functionality (exempt, like every other share command).
    "section.totp": frozenset(
        {
            "add_totp_key",
            "update_totp_key",
            "remove_totp_key",
            "link_totp_key",
            "claim_totp_key",
            "migrate_totp_to_plugin",
        }
    ),
    # Scenarios: recording/replay lifecycle plus the browser-runtime session
    # capture surface that exists to feed scenario recording.
    # Ownership: domains/scenarios, domains/browser (session record/replay).
    "section.scenarios": frozenset(
        {
            "append_scenario_run",
            "delete_recorded_scenario",
            "duplicate_recorded_scenario",
            "list_recorded_scenarios",
            "list_scenario_revisions",
            "list_scenario_runs",
            "mark_recorded_scenario_played",
            "reindex_recorded_scenarios",
            "rollback_recorded_scenario",
            "set_recorded_scenario_favorite",
            "set_recorded_scenario_tier",
            "update_recorded_scenario",
            "upsert_recorded_scenario",
            "replay_preflight",
            "mcp_list_recorded_scenarios",
            "mcp_read_scenario_file_json",
            "mcp_write_scenario_file_json",
            "save_browser_session",
            "load_browser_session",
            "clear_browser_session",
        }
    ),
}

#: Reverse lookup: command name → required permission key.
COMMAND_PERMISSION_MAP: dict[str, str] = {
    name: key for key, names in SECTION_ASSIGNMENTS.items() for name in names
}

# ── Plugin namespace mapping ──────────────────────────────────────────────────
#
# ``plugin.{id}.{cmd}`` commands never enter the registry; the dispatcher
# routes them to the plugin runtime.  Only plugins with a clear single-section
# owner are mapped.  Unknown plugins MUST NOT be blocked merely because no
# mapping exists — absence of a mapping means no additional restriction.

PLUGIN_SECTION_MAP: dict[str, str] = {
    "stitch-mail": "section.mail",
    "stitch-totp": "section.totp",
}

#: Dual-route command-name prefixes whose ONLY serving implementation is a
#: section-owned service plugin.  These names never enter the command registry
#: (the built-in handlers were removed in the plugin migration), so the exact
#: name map cannot cover them — but dispatcher enforcement resolves names
#: before dual routing, so a narrow prefix rule closes the gap.  Kept in sync
#: with ``plugin_runtime/mail_dual.py`` (``email_*`` / ``email_inbox_*`` and
#: the bare counter/profile commands are served exclusively by stitch-mail).
#: Only prefixes with a clear single-section owner are listed; unknown names
#: are never blocked merely because no rule exists.
DUAL_ROUTE_PREFIX_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("section.mail", ("email_", "email_inbox_")),
)

#: Bare dual-routed names (no prefix) served exclusively by a section-owned
#: plugin — same rationale as :data:`DUAL_ROUTE_PREFIX_RULES`.
DUAL_ROUTE_NAME_RULES: dict[str, str] = {
    "get_email_counter": "section.mail",
    "set_email_counter": "section.mail",
    "claim_email_inbox_profile": "section.mail",
}

# ── Documented exemptions ─────────────────────────────────────────────────────
#
# Every mutating registry command without authorization metadata must appear
# here with a reason.  Reasons are shared per group for auditability.

_R_ACCOUNTS = (
    "core accounts surface shared by every section (Dashboard/Accounts/Groups); "
    "object-level ownership checks apply instead of a section binding"
)
_R_GROUPS = (
    "groups/sharing is a first-class surface with no dedicated section.* key; "
    "membership/ownership checks apply"
)
_R_AUTHN = (
    "authentication/session bootstrap must stay reachable pre-authorization "
    "(login/session flows); binding a section would deadlock sign-in"
)
_R_SHARED_UTIL = (
    "cross-section host/IDE utility invoked from many surfaces (dashboard, "
    "accounts, autoreg); no single owning section"
)
_R_PATCHER = (
    "desktop-only patcher surface (route is desktop-gated in the UI, outside "
    "every section); no section key applies"
)
_R_PROFILES = (
    "browser-profile runtime is shared by autoreg, scenarios and accounts "
    "surfaces; no single owning section"
)
_R_PROXYLIB = (
    "proxy library is shared infrastructure consumed by accounts, autoreg and "
    "tools surfaces; no single owning section"
)
_R_REPLENISH = (
    "replenishment pipeline straddles autoreg (account creation) and "
    "automation (background scheduling); ownership ambiguous by design"
)
_R_PLUGIN_CTRL = (
    "plugin control plane / marketplace surface has no dedicated section.* key"
)
_R_PROMPTS = (
    "prompt templates are consumed by both autoreg flows and AI surfaces; "
    "ownership ambiguous"
)
_R_MCP = (
    "MCP introspection/bridge command available to the local operator "
    "transport regardless of UI sections"
)
_R_SETTINGS_MANUAL = (
    "settings/log surface already enforces section.settings/section.logs "
    "manually inside the handler (pre-existing enforcement, kept intact)"
)
_R_AWS = (
    "AWS accounts surface has no dedicated section.* key in the v1 matrix"
)
_R_SSO = (
    "SSO cache is shared account/IDE-login infrastructure used across sections"
)
_R_MISC_SHARED = (
    "shared diagnostics/reporting surface reachable from multiple sections"
)


def _exempt(names: list[str], reason: str) -> dict[str, str]:
    return dict.fromkeys(names, reason)


EXEMPTIONS: dict[str, str] = {
    **_exempt(
        [
            "add_account",
            "archive_account",
            "auto_login",
            "bind_machine_id_to_account",
            "bulk_delete_accounts",  # additionally action.bulk_delete-enforced in handler
            "bulk_refresh_quota",
            "check_account_status",
            "claim_account",  # additionally action.claim-enforced in handler
            "clear_account_profile_session",
            "confirm_account_profile_session",
            "delete_account",
            "generate_machine_id",
            "generate_new_machine_id",
            "get_account_bindings",
            "import_accounts_payload",  # additionally action.export_accounts-family checks in handler
            "open_account_browser",
            "open_account_profile_session",
            "patch_machine_id",
            "refresh_account",
            "refresh_accounts",
            "set_account_browser_engine",
            "set_account_proxy",
            "set_active_account",
            "unbind_account",
            "check_windsurf_balance",  # account-card balance action in the Accounts surface
            "get_windsurf_token",  # account-secret reveal in the Accounts surface
            "reveal_account_secrets",  # explicit audited lazy secret reveal in the Accounts surface
            "update_account_metadata",
            "update_account_notes_tags",
            "update_account_token",
        ],
        _R_ACCOUNTS,
    ),
    **_exempt(
        [
            "group_plugin_toggle",
            "groups_create",
            "groups_delete",
            "groups_invite",
            "groups_invite_resolve",
            "groups_invite_revoke",
            "groups_leave",
            "groups_quota_rule_delete",
            "groups_quota_rule_set",
            "groups_remove_member",
            "groups_set_quota",
            "groups_share_account",
            "groups_share_credential",
            "groups_transfer_ownership",
            "groups_unshare_account",
            "groups_unshare_credential",
            "groups_update",
            "proxy_share_group",
            "proxy_unshare_group",
            "totp_share_group",
            "totp_unshare_group",
        ],
        _R_GROUPS,
    ),
    **_exempt(
        [
            "cancel_oauth_session",
            "check_google_oauth_callback",
            "disconnect_google_oauth",
            "exchange_oauth_code",
            "generate_pkce_challenge",
            "get_google_oauth_status",
            "get_oauth_sessions_count",
            "handle_google_oauth_callback",
            "login_telegram",
            "refresh_oauth_token",
            "start_google_oauth",
            "start_oauth_pkce",
            "start_oauth_session",
        ],
        _R_AUTHN,
    ),
    **_exempt(
        [
            "copy_to_clipboard",
            "detect_ides",
            "get_cloakbrowser_path",
            "get_ide_paths",
            "get_providers",
            "get_proxy_status",
            "launch_ide",
            "open_in_browser",
            "open_url_in_browser",
            "open_web_login_browser",
            "restart_ide",
            "test_proxy",
        ],
        _R_SHARED_UTIL,
    ),
    **_exempt(
        [
            "apply_kiro_patch_with_config",
            "apply_patch",
            "check_kiro_patch_status",
            "get_kiro_patch_config",
            "get_patch_status",
            "list_backups",
            "remove_kiro_patch",
            "remove_patch",
            "restore_backup",
            "save_kiro_patch_config",
            "update_shard_engine",
        ],
        _R_PATCHER,
    ),
    **_exempt(
        [
            "delete_profile_rust",
            "export_profile_bundle_rust",
            "generate_profile_rust",
            "get_or_create_profile_rust",
            "get_profile_settings_rust",
            "import_profile_bundle_rust",
            "load_profile_rust",
            "rename_profile_alias_rust",
            "save_profile_rust",
            "save_profile_settings_rust",
        ],
        _R_PROFILES,
    ),
    **_exempt(
        [
            "claim_proxy_library_entry",
            "create_or_get_proxy_library_entry",
            "create_proxy_library_entry",
            "delete_proxy_library_entry",
            "get_proxy_library_usage",
            "import_proxy_library_bulk",
            "parse_proxy_library_input",
            "test_proxy_library_draft",
            "update_proxy_library_entry",
        ],
        _R_PROXYLIB,
    ),
    **_exempt(
        [
            "get_replenishment_settings",
            "get_replenishment_status",
            "start_replenishment",
            "stop_replenishment",
            "trigger_replenishment",
        ],
        _R_REPLENISH,
    ),
    **_exempt(
        [
            "dist_activate",
            "dist_deactivate",
            "sandbox_install",
            "sandbox_restart",
            "sandbox_uninstall",
            "submit_for_review",
            "submit_override",
            "submit_plugin",
        ],
        _R_PLUGIN_CTRL,
    ),
    **_exempt(
        [
            "copy_default_prompts",
            "get_default_prompt_content",
            "get_prompt_content",
            "list_available_prompts",
            "reset_prompt_to_default",
            "save_prompt_content",
        ],
        _R_PROMPTS,
    ),
    **_exempt(
        [
            "mcp_get_python_job_status",
            "mcp_get_server_info",
            "mcp_wait_python_job",
            "get_python_job_status",
        ],
        _R_MCP,
    ),
    **_exempt(
        [
            "update_settings",
        ],
        _R_SETTINGS_MANUAL,
    ),
    **_exempt(
        [
            "create_aws_account",
            "delete_aws_account",
            "get_available_aws_accounts",
            "get_aws_account_by_id",
            "get_aws_accounts",
            "get_aws_accounts_stats",
            "increment_aws_account_use",
            "update_aws_account_browser_profile",
            "update_aws_account_status",
        ],
        _R_AWS,
    ),
    **_exempt(
        [
            "clear_sso_cache",
            "write_sso_cache",
        ],
        _R_SSO,
    ),
    **_exempt(
        [
            "add_app_log",
            "add_log",
            "discard_report",
            "emit_event",
            "get_app_version",
            "get_backend_health",
            "get_cache_stats",
            "get_status",
            "send_report",
            "provider_checkin",
        ],
        _R_MISC_SHARED,
    ),
}


# ── Resolution ────────────────────────────────────────────────────────────────


def plugin_permission_for(command_name: str) -> str | None:
    """Return the required permission for a ``plugin.{id}.{cmd}`` name, or None.

    Only plugin IDs with a clear single-section owner are mapped
    (:data:`PLUGIN_SECTION_MAP`); unknown plugins return ``None`` and are not
    blocked merely because no mapping exists.
    """
    if not command_name.startswith("plugin."):
        return None
    parts = command_name.split(".", 2)
    if len(parts) < 3:
        return None
    return PLUGIN_SECTION_MAP.get(parts[1])


def resolve_required_permission(command_name: str, meta_required: str | None = None) -> str | None:
    """Resolve the effective required permission key for *command_name*.

    Resolution order:
      1. ``meta_required`` — explicit ``CommandMeta.required_permission`` set
         at the registration site wins over everything.
      2. Plugin-namespace mapping for ``plugin.{id}.{cmd}`` names.
      3. Central :data:`COMMAND_PERMISSION_MAP` exact-name assignment.
      4. ``None`` — unrestricted (either exempted or read-only/shared).
    """
    if meta_required:
        return meta_required
    plugin_key = plugin_permission_for(command_name)
    if plugin_key is not None:
        return plugin_key
    exact = COMMAND_PERMISSION_MAP.get(command_name)
    if exact is not None:
        return exact
    if command_name in EXEMPTIONS:
        # A documented exemption is an explicit "no section restriction"
        # decision and wins over prefix-based rules.
        return None
    bare = DUAL_ROUTE_NAME_RULES.get(command_name)
    if bare is not None:
        return bare
    for key, prefixes in DUAL_ROUTE_PREFIX_RULES:
        if command_name.startswith(prefixes):
            return key
    return None


# ── Enforcement ───────────────────────────────────────────────────────────────


async def permission_allows(caller_role: str | None, key: str) -> bool:
    """Return True when *caller_role* holds permission *key*.

    Semantics mirror :func:`stitch_backend.domains.auth.permissions.ensure_permission`:
    auth disabled (single-trusted-user desktop) → allow unconditionally;
    ``admin`` → always allow; otherwise consult the role-permission matrix.
    """
    from stitch_backend.config import get_settings

    if not get_settings().auth_enabled:
        return True  # desktop: everything allowed
    if caller_role == "admin":
        return True
    from stitch_backend.database import run_in_read_session
    from stitch_backend.domains.auth.permissions import _is_allowed

    return await run_in_read_session(lambda db: _is_allowed(db, caller_role, key))


async def enforce_required_permission(command_name: str, meta_required: str | None, caller_role: str | None) -> str | None:
    """Check the centralized binding; return the denied key or ``None`` when allowed.

    Pure decision helper so both the HTTP dispatcher (raises 403) and the
    invoke layer (raises ``PermissionDeniedError``) share identical semantics.
    """
    key = resolve_required_permission(command_name, meta_required)
    if key is None:
        return None
    if await permission_allows(caller_role, key):
        return None
    return key
