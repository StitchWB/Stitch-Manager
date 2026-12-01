import os
import sys

import pytest

from stitch_backend.domains.python_jobs.commands import cmd_run_python_script
from stitch_backend.domains.python_jobs.sandbox import (
    sanitized_subprocess_env,
    validate_python_binary,
    validate_python_script,
)


def test_sanitized_env_removes_inherited_and_override_secrets(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("STITCH_SESSION_TOKEN", "token")
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))

    env = sanitized_subprocess_env({"NORMAL_FLAG": "1", "CUSTOM_SECRET": "x"})
    assert env["NORMAL_FLAG"] == "1"
    assert "OPENAI_API_KEY" not in env
    assert "STITCH_SESSION_TOKEN" not in env
    assert "CUSTOM_SECRET" not in env


def test_shell_binary_is_rejected_as_python_binary():
    with pytest.raises(ValueError, match="shell binaries"):
        validate_python_binary("cmd.exe")
    with pytest.raises(ValueError, match="shell binaries"):
        validate_python_binary(r"C:\Windows\System32\cmd.exe")


def test_non_python_binary_is_rejected():
    with pytest.raises(ValueError, match="Python interpreter"):
        validate_python_binary(r"C:\tools\notepad.exe")


def test_python_script_must_exist_and_be_python(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        validate_python_script(str(tmp_path / "missing.py"))
    other = tmp_path / "tool.exe"
    other.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match=".py"):
        validate_python_script(str(other))


async def test_run_python_script_scrubs_secret_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("TEST_BACKEND_API_KEY", "backend-secret")
    script = tmp_path / "print_env.py"
    script.write_text(
        "import os\n"
        "print('secret=' + str(os.environ.get('TEST_BACKEND_API_KEY')))\n"
        "print('override=' + str(os.environ.get('OVERRIDE_TOKEN')))\n"
        "print('normal=' + str(os.environ.get('NORMAL_FLAG')))\n",
        encoding="utf-8",
    )
    output = await cmd_run_python_script(
        {
            "scriptPath": str(script),
            "env": {"OVERRIDE_TOKEN": "smuggled", "NORMAL_FLAG": "ok"},
            "pythonBinary": sys.executable,
        }
    )
    assert "secret=None" in output
    assert "override=None" in output
    assert "normal=ok" in output
