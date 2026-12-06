from __future__ import annotations

import json
from typing import TYPE_CHECKING

from stitch_plugin_tools import doctor

if TYPE_CHECKING:
    from pathlib import Path


def test_module_spawns_are_found() -> None:
    src = (
        "import shutil, subprocess, asyncio\n"
        "shutil.which('git')\n"
        "subprocess.run(['npm', 'ci'])\n"
        "subprocess.check_output('docker ps')\n"
        "asyncio.create_subprocess_exec('node', 'x.js')\n"
    )
    assert [p for _, p in doctor.find_tool_calls(src)] == ["git", "npm", "docker", "node"]


def test_method_names_are_not_spawns() -> None:
    src = (
        "client.call('runner_list')\n"
        "self._run('info')\n"
        "backend.run('logs')\n"
        "pool.check_output\n"
    )
    assert doctor.find_tool_calls(src) == []


def test_absolute_and_variable_programs_are_ignored() -> None:
    src = (
        "import subprocess, shutil\n"
        "subprocess.run([git, 'status'])\n"
        "subprocess.run(['C:/tools/git.exe', 'status'])\n"
        "subprocess.run(['./bin/tool'])\n"
        "shutil.which(name)\n"
    )
    assert doctor.find_tool_calls(src) == []


def test_unparsable_source_is_skipped() -> None:
    assert doctor.find_tool_calls("def broken(:\n") == []


def _plugin(tmp_path: Path, body: str, capabilities: list[str] | None = None) -> Path:
    pkg = tmp_path / "pkg"
    (pkg / "mod").mkdir(parents=True)
    (pkg / "tests").mkdir()
    manifest = {"id": "doc-probe", "capabilities": capabilities or []}
    (pkg / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (pkg / "mod" / "service.py").write_text(body, encoding="utf-8")
    (pkg / "tests" / "test_x.py").write_text("import shutil\nshutil.which('ignored-in-tests')\n", encoding="utf-8")
    return pkg


def test_diagnose_reports_missing_tool(tmp_path: Path) -> None:
    pkg = _plugin(tmp_path, "import shutil\nshutil.which('definitely-not-a-tool-xyz')\n")
    report = doctor.diagnose(pkg)
    assert [m["program"] for m in report["missing_tools"]] == ["definitely-not-a-tool-xyz"]
    assert report["missing_tools"][0]["file"] == "mod/service.py"
    assert report["host_driver"] is False


def test_diagnose_resolvable_tool_is_clean(tmp_path: Path) -> None:
    pkg = _plugin(tmp_path, "import shutil\nshutil.which('python')\n", ["host_driver"])
    report = doctor.diagnose(pkg)
    assert report["missing_tools"] == []
    assert report["host_driver"] is True


def test_run_doctor_exit_codes(tmp_path: Path, capsys) -> None:
    pkg = _plugin(tmp_path, "import shutil\nshutil.which('definitely-not-a-tool-xyz')\n")
    assert doctor.run_doctor(pkg) == 1
    assert "definitely-not-a-tool-xyz" in capsys.readouterr().out
    assert doctor.run_doctor(tmp_path / "nowhere") == 2


def test_cli_registers_doctor_and_dev() -> None:
    from stitch_plugin_tools.cli_parsers import _build_parser

    parser = _build_parser()
    assert parser.parse_args(["doctor", "pkg", "--json"]).json is True
    assert parser.parse_args(["dev", "pkg", "--keep"]).keep is True
