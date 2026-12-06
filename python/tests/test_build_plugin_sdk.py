"""stitch-plugin-sdk staging: the tooling runs without the backend tree."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_plugin_sdk.py"
_spec = importlib.util.spec_from_file_location("build_plugin_sdk", _SCRIPT)
assert _spec is not None and _spec.loader is not None
sdk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sdk)

_PROBE = """
import sys
import stitch_plugin_tools.__main__, stitch_plugin_tools.gates
import stitch_plugin_tools.runtool, stitch_plugin_tools.scaffold, stitch_plugin_tools.typegen
heavy = [m for m in ("fastapi", "litellm", "patchright", "stitch_backend", "sqlalchemy") if m in sys.modules]
assert not heavy, heavy
import autoreg
assert (autoreg.__file__ or "").endswith("__init__.py")
print("ok")
"""


def test_stage_layout_and_isolated_imports(tmp_path: Path) -> None:
    project = sdk.stage(tmp_path / "project")
    src = project / "src"
    assert (project / "pyproject.toml").read_text(encoding="utf-8").count("stitch-plugin =") == 1
    assert (src / "stitch_plugin_tools" / "_bundled" / "rpc_server_canon.py").is_file()
    assert (src / "autoreg" / "__init__.py").read_text(encoding="utf-8") == ""
    assert not (src / "autoreg" / "providers").exists()
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(src)
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120
    )
    assert proc.returncode == 0, proc.stderr[-800:]
    assert proc.stdout.strip() == "ok"


def test_scaffold_and_check_from_stage(tmp_path: Path) -> None:
    src = sdk.stage(tmp_path / "project") / "src"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(PYTHONPATH=str(src), PYTHONIOENCODING="utf-8")
    work = tmp_path / "work"
    work.mkdir()

    def cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "stitch_plugin_tools", *args],
            cwd=work, env=env, capture_output=True, text=True, timeout=300,
        )

    assert cli("new", "--id", "sdk-probe", "sdk-probe").returncode == 0
    checked = cli("check", "sdk-probe")
    assert checked.returncode == 0, checked.stdout[-800:] + checked.stderr[-800:]
