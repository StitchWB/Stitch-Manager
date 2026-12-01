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
    }
    stale = sorted(name for name in _CONTROL_PLANE_COMMANDS if name not in registered and name not in direct_actions)
    assert stale == []


def test_direct_rest_mutation_actions_are_deferrable_in_alarm_mode():
    for name in (
        "compression_config_update", "api_keys_set", "profile_fingerprint_generate",
        "profile_fingerprint_delete", "profile_settings_save", "profile_settings_delete",
        "profile_alias_rename", "profile_bundle_export", "profile_bundle_import",
    ):
        result = assess_command(name, {"path": "x"}, GuardMode.ALARM)
        assert result.decision == Decision.DEFER, name
