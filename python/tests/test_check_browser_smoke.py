"""Real-run and sabotage tests for scripts/check-browser-smoke.mjs."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GATE = REPO / "scripts" / "check-browser-smoke.mjs"
NODE = "node"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        not (REPO / "node_modules" / "playwright-core").exists(),
        reason="playwright-core is not installed (run npm install)",
    ),
]


def _run(*extra: str) -> subprocess.CompletedProcess:
    # Redirect to temp files instead of PIPE: on Windows the browser/v8
    # grandchildren inherit the pipe handles, so communicate() can wait for
    # EOF forever even after the node process itself has exited.
    import tempfile

    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8") as out, (
        tempfile.TemporaryFile(mode="w+t", encoding="utf-8")
    ) as err:
        proc = subprocess.run(
            [NODE, str(GATE), *extra],
            stdout=out,
            stderr=err,
            text=True,
            timeout=180,
            cwd=REPO,
        )
        out.seek(0)
        err.seek(0)
        return subprocess.CompletedProcess(
            proc.args, proc.returncode, out.read(), err.read()
        )


def _payload(result: subprocess.CompletedProcess) -> dict:
    for line in reversed(result.stdout.strip().splitlines()):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    return {}


def _skip_when_no_browser(payload: dict) -> None:
    if payload.get("skipped"):
        pytest.skip(payload.get("reason", "browser unavailable"))


def test_browser_smoke_green():
    result = _run()
    payload = _payload(result)
    _skip_when_no_browser(payload)
    assert result.returncode == 0, result.stdout + result.stderr
    assert payload.get("ok") is True


def test_browser_smoke_fails_when_probe_export_missing():
    result = _run("--probe-export", "definitelyNotAnExport")
    payload = _payload(result)
    _skip_when_no_browser(payload)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "definitelyNotAnExport" in result.stdout + result.stderr