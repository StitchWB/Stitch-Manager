"""Canonical security-control settings keys.

``update_settings`` is a generic batch-upsert bypass around the more specific
security-control routes.  Policy classification and operator step-up therefore
need one shared structural key predicate; keeping separate copies would let a
new protection key drift into only one enforcement layer.
"""

from __future__ import annotations

from typing import Any

# Keys whose mutation can weaken authentication, guard enforcement, HoloNe
# inspection, or the gateway compression control plane.  The camel/snake pairs
# are deliberate: legacy per-key rows and the validated background-manager blob
# use different spellings, and both remain accepted persisted representations.
_SECURITY_CONTROL_EXACT_KEYS = frozenset({
    "auth.enforce_login",
    # The background-manager blob is rewritten as a whole and embeds HoloNe /
    # compression controls, so any write to the blob is security-relevant even
    # when the operator only meant to change an ordinary scheduler field.
    "background_manager_config",
    "holone_enabled",
    "holoneEnabled",
    "holone_mode",
    "holoneMode",
    "compression_enabled",
    "compressionEnabled",
    "rtk_enabled",
    "rtkEnabled",
    "caveman_enabled",
    "cavemanEnabled",
    "caveman_level",
    "cavemanLevel",
    "input_compression_enabled",
    "inputCompressionEnabled",
    "output_compression_enabled",
    "outputCompressionEnabled",
    "preserve_system_prompt",
    "preserveSystemPrompt",
    "auto_trigger_threshold",
    "autoTriggerThreshold",
})

_SECURITY_CONTROL_PREFIXES = ("security.guard.",)


def settings_contain_security_control_key(value: Any) -> bool:
    """Return True when a settings-shaped value contains a protected key.

    The recursion is intentional and conservative: structured settings values
    (notably ``background_manager_config``) may carry control keys below their
    top level.  Key names define the boundary; ordinary values mentioning these
    strings do not count.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            key_s = str(key)
            if key_s in _SECURITY_CONTROL_EXACT_KEYS or key_s.startswith(_SECURITY_CONTROL_PREFIXES):
                return True
            if settings_contain_security_control_key(item):
                return True
    elif isinstance(value, list):
        return any(settings_contain_security_control_key(item) for item in value)
    return False
