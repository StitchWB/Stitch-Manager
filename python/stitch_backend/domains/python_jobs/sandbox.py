"""Structural subprocess restrictions for caller-controlled Python execution.

The security guard decides *whether* execution may proceed.  This module
reduces the blast radius of execution once it has been allowed: the process
does not inherit backend credentials and cannot use shell wrappers as a fake
"Python binary".
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

_SECRET_KEY_RE = re.compile(
    r"(secret|token|password|passwd|credential|cookie|authorization|api[_-]?key|private[_-]?key)",
    re.IGNORECASE,
)

# Keep the process usable without inheriting the backend's operational
# credential material.  Callers may pass additional non-secret variables
# explicitly through the command payload.
_BASE_ENV_EXACT = {
    "PATH",
    "PATHEXT",
    "COMSPEC",
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "USER",
    "LOGNAME",
    "SHELL",
    "LANG",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
    "VIRTUAL_ENV",
}

_SHELL_BINARY_NAMES = {
    "cmd",
    "cmd.exe",
    "powershell",
    "powershell.exe",
    "pwsh",
    "pwsh.exe",
    "bash",
    "bash.exe",
    "sh",
    "sh.exe",
    "wscript",
    "wscript.exe",
    "cscript",
    "cscript.exe",
    "mshta",
    "mshta.exe",
    "rundll32",
    "rundll32.exe",
    "regsvr32",
    "regsvr32.exe",
}


def is_sensitive_env_name(name: str) -> bool:
    return bool(_SECRET_KEY_RE.search(name))


def sanitized_subprocess_env(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a minimal environment with credential-looking variables removed.

    Python import-path controls are part of the code-execution trust boundary.
    Approved jobs intentionally ignore caller/environment-supplied
    ``PYTHONPATH``/``PYTHONHOME``/``PYTHONUSERBASE`` and disable user-site
    packages; otherwise a mutable module outside the approved static closure
    could shadow the bytes the operator reviewed.
    """
    blocked_python_import_controls = {"PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE"}
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        if key.upper() in blocked_python_import_controls:
            continue
        if key in _BASE_ENV_EXACT or key.startswith("LC_"):
            env[key] = value
    for key, value in (overrides or {}).items():
        key_s = str(key)
        if key_s.upper() in blocked_python_import_controls or key_s.upper() == "PYTHONNOUSERSITE":
            continue
        if is_sensitive_env_name(key_s):
            continue
        value_s = str(value)
        if len(value_s) <= 4096:
            env[key_s] = value_s
    # Any non-empty value disables per-user site-packages.  Set it after
    # overrides so a caller cannot weaken the isolation with ``0``/``false``.
    env["PYTHONNOUSERSITE"] = "1"
    return env


def validate_python_binary(python_binary: str) -> str:
    """Validate caller-supplied interpreter path.

    ``sys.executable`` is always accepted.  Other binaries must look like a
    Python executable rather than a shell or script host.  This does not try
    to prove that the file is a genuine interpreter; the approval guard remains
    responsible for the authorization decision.
    """
    candidate = str(python_binary or sys.executable)
    resolved_path = Path(candidate)
    if not resolved_path.is_absolute() or not resolved_path.exists():
        found = shutil.which(candidate)
        if found:
            resolved_path = Path(found)
    raw_basename = candidate.replace("\\", "/").split("/")[-1].lower()
    basename = raw_basename or resolved_path.name.lower()
    if basename in _SHELL_BINARY_NAMES:
        raise ValueError(f"shell binaries cannot be used as pythonBinary: {basename}")
    stem = basename[:-4] if basename.endswith(".exe") else os.path.splitext(basename)[0]
    if candidate != sys.executable and not stem.startswith("python"):
        raise ValueError(f"pythonBinary must be a Python interpreter: {basename}")
    if not resolved_path.exists() or not resolved_path.is_file():
        raise ValueError(f"pythonBinary does not exist: {candidate}")
    return str(resolved_path)


def validate_python_script(script_path: str) -> str:
    """Require an existing Python file rather than an arbitrary executable."""
    candidate = str(script_path)
    path = Path(candidate).expanduser()
    if not path.is_absolute():
        try:
            from stitch_backend.config import REPO_ROOT

            path = REPO_ROOT / path
        except Exception:
            path = path.absolute()
    if path.suffix.lower() != ".py":
        raise ValueError("scriptPath must point to a .py file")
    if not path.exists() or not path.is_file():
        raise ValueError(f"scriptPath does not exist: {candidate}")
    return str(path)
