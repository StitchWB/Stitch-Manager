"""CI-style inventory checks for declarative command risk metadata."""

import asyncio

from stitch_backend.bootstrap import bootstrap
from stitch_backend.core.command_registry import get_command_meta
from stitch_backend.domains.security_guard.policy import Decision, GuardMode, assess_command

EXPECTED_RISK_METADATA = {
    "run_python_script": {"execution"},
    "start_python_job": {"execution"},
    "bulk_export_accounts": {"secret_access"},
    "gateway_export_payload": {"secret_access"},
    "install_local_plugin": {"control_plane_mutation", "execution"},
    "install_marketplace_plugin": {"control_plane_mutation", "execution"},
    "sandbox_install": {"control_plane_mutation", "execution"},
    "model_sync_apply": {"control_plane_mutation"},
    "security_guard_set_mode": {"control_plane_mutation", "security_weakening"},
    "set_openai_api_keys": {"secret_access", "control_plane_mutation"},
    "get_openai_api_keys": {"secret_access"},
    "save_proxy_config": {"control_plane_mutation", "network_egress"},
    "clear_logs": {"control_plane_mutation"},
    "ack_monitoring_alerts": {"control_plane_mutation"},
    "upsert_composed_flow": {"control_plane_mutation", "execution"},
    "add_account": {"secret_access", "control_plane_mutation"},
    "update_account_token": {"secret_access", "control_plane_mutation"},
    "import_accounts_payload": {"secret_access", "control_plane_mutation"},
    "auto_register": {"execution"},
    "start_python_autoreg_job": {"execution"},
    "create_scheduler_template": {"execution", "control_plane_mutation"},
    "create_scheduled_task_from_template": {"execution"},
    "update_shard_engine": {"execution", "control_plane_mutation"},
    "list_totp_keys": {"secret_access"},
    "read_file_text": {"secret_access"},
    "send_python_job_control": {"execution", "control_plane_mutation"},
}


def test_sensitive_commands_have_declarative_risk_metadata():
    asyncio.run(bootstrap())
    missing = {}
    for name, expected in EXPECTED_RISK_METADATA.items():
        actual = set(get_command_meta(name).risk_categories)
        if not expected.issubset(actual):
            missing[name] = {"expected": sorted(expected), "actual": sorted(actual)}
    assert not missing, missing


def test_registered_execution_metadata_drives_guard_policy():
    import stitch_backend.domains.python_jobs.commands  # noqa: F401

    result = assess_command(
        "run_python_script",
        {"scriptPath": "python/tests/test_security_command_metadata.py"},
        GuardMode.ALARM,
    )
    assert result.decision == Decision.DEFER
    assert "execution" in result.categories


def test_policy_fallback_inventory_names_real_commands_or_direct_actions():
    from stitch_backend.core.command_registry import list_commands
    from stitch_backend.domains.security_guard.policy import _CONTROL_PLANE_COMMANDS

    asyncio.run(bootstrap())
    registered = set(list_commands())
    direct_actions = {
        "holone_config_update", "auth_policy_update", "auth_permission_update",
        "auth_user_create", "auth_user_update_role", "auth_user_delete",
        "compression_config_update", "api_keys_set", "profile_fingerprint_generate",
        "profile_fingerprint_delete", "profile_settings_save", "profile_settings_delete",
        "profile_alias_rename", "profile_bundle_export", "profile_bundle_import",
        "dist_issue_code", "dist_revoke_code", "dist_audience_set", "dist_audience_reset", "api_keys_get",
        "partner_channel_create", "partner_channel_update", "partner_channel_delete",
    }
    stale = sorted(name for name in _CONTROL_PLANE_COMMANDS if name not in registered and name not in direct_actions)
    assert stale == []


def test_direct_rest_mutation_actions_are_deferrable_in_alarm_mode():
    for name in (
        "compression_config_update", "api_keys_set", "profile_fingerprint_generate",
        "profile_fingerprint_delete", "profile_settings_save", "profile_settings_delete",
        "profile_alias_rename", "profile_bundle_export", "profile_bundle_import",
        "dist_issue_code", "dist_revoke_code", "dist_audience_set", "dist_audience_reset", "api_keys_get",
        "partner_channel_create", "partner_channel_update", "partner_channel_delete",
    ):
        result = assess_command(name, {"path": "x"}, GuardMode.ALARM)
        assert result.decision == Decision.DEFER, name


def test_secretful_account_listing_is_deferrable_in_alarm_mode():
    result = assess_command("list_accounts", {"includeSecrets": True}, GuardMode.ALARM)
    assert result.decision == Decision.DEFER
    assert "secret_access" in result.categories

    safe = assess_command("list_accounts", {"includeSecrets": False}, GuardMode.ALARM)
    assert safe.decision == Decision.ALLOW
