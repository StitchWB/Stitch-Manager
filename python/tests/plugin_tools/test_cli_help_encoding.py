from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_PYTHON_DIR = Path(__file__).resolve().parents[2]


def test_new_help_survives_cp1251_pipe() -> None:
    env = {**os.environ, "PYTHONIOENCODING": "cp1251"}
    env.pop("PYTHONUTF8", None)
    proc = subprocess.run(
        [sys.executable, "-m", "stitch_plugin_tools", "new", "--help"],
        cwd=_PYTHON_DIR,
        env=env,
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr.decode("cp1251", "replace")[-400:]
    assert b"--icon" in proc.stdout
