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
    # Print presence booleans rather than raw secret-named values: stdout is
    # intentionally scrubbed, so a raw ``secret=None`` probe would be masked
    # even when the variable was correctly stripped from the child process.
    script.write_text(
        "import os\n"
        "print('inherited_absent=' + str(os.environ.get('TEST_BACKEND_API_KEY') is None))\n"
        "print('override_absent=' + str(os.environ.get('OVERRIDE_TOKEN') is None))\n"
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
    assert "inherited_absent=True" in output
    assert "override_absent=True" in output
    assert "normal=ok" in output


async def test_run_python_script_redacts_credentials_in_stdout(monkeypatch, tmp_path):
    script = tmp_path / "leak.py"
    script.write_text(
        "print('proxy=socks5h://user:pass@example.test:1080')\n"
        "print('token=abcd123456789')\n",
        encoding="utf-8",
    )
    output = await cmd_run_python_script(
        {"scriptPath": str(script), "pythonBinary": sys.executable}
    )
    assert "user:pass" not in output
    assert "abcd123456789" not in output
    assert "***REDACTED***" in output


async def test_python_job_manager_redacts_result_payload(tmp_path):
    import asyncio

    from stitch_backend.domains.python_jobs.service import PythonJobManager

    script = tmp_path / "result.py"
    script.write_text(
        "import json\n"
        "print(json.dumps({"
        "'refreshToken': 'refresh-secret', "
        "'proxy': 'socks5h://user:pass@example.test:1080', "
        "'passwordLength': 12"
        "}))\n",
        encoding="utf-8",
    )
    manager = PythonJobManager()
    job = await manager.start(
        script_path=str(script), python_binary=sys.executable, timeout_ms=10_000
    )
    for _ in range(100):
        if job.state != "running":
            break
        await asyncio.sleep(0.02)

    assert job.state == "succeeded"
    assert job.result_payload["refreshToken"] == "***REDACTED***"
    assert job.result_payload["proxy"] == "socks5h://***REDACTED***@example.test:1080"
    assert job.result_payload["passwordLength"] == 12


def test_sanitized_env_ignores_python_import_path_controls(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "inherited-pythonpath")
    monkeypatch.setenv("PYTHONHOME", "inherited-pythonhome")
    env = sanitized_subprocess_env({
        "PYTHONPATH": "override-pythonpath",
        "PYTHONHOME": "override-pythonhome",
        "PYTHONUSERBASE": "override-userbase",
        "PYTHONNOUSERSITE": "0",
    })
    assert "PYTHONPATH" not in env
    assert "PYTHONHOME" not in env
    assert "PYTHONUSERBASE" not in env
    assert env["PYTHONNOUSERSITE"] == "1"
