"""`doctor`: what a plugin sees inside the host sandbox, before it bites.

The host spawns every plugin with a reduced PATH (interpreter + system
dirs), a per-plugin scoped TEMP and, for HOME/USERPROFILE, the same scoped
dir. ``run`` keeps the real HOME for convenience, so code that works in the
playground can still break once installed. ``doctor`` prints the host-side
environment and statically finds host tools the plugin invokes by bare name
(``shutil.which("git")``, ``subprocess.run(["npm", ...])``) that the
reduced PATH will not resolve.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import sys
from typing import TYPE_CHECKING, Any

from autoreg.plugin.childenv import HOST_ENV, build_child_env, minimal_path, scoped_tmp_dir

if TYPE_CHECKING:
    from pathlib import Path

# module.attr spawn points; bare names only where the name is unambiguous
# (`run`/`call` are everyday method names on unrelated objects)
_MODULE_CALLS = {
    "subprocess": frozenset({"run", "Popen", "call", "check_call", "check_output"}),
    "shutil": frozenset({"which"}),
    "asyncio": frozenset({"create_subprocess_exec"}),
}
_BARE_CALLS = frozenset({"Popen", "check_call", "check_output", "which", "create_subprocess_exec"})
_SKIP_DIRS = frozenset({"_vendor", "__pycache__", ".git", ".venv", "node_modules", "tests"})


def _literal_program(node: ast.expr) -> str | None:
    """First argv element when it is a plain string literal."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.split()[0] if node.value.strip() else None
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        first = node.elts[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return first.value
    return None


def find_tool_calls(source: str) -> list[tuple[int, str]]:
    """(line, program) for host tools invoked by bare name in ``source``."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            spawn = func.attr in _MODULE_CALLS.get(func.value.id, frozenset())
        else:
            spawn = isinstance(func, ast.Name) and func.id in _BARE_CALLS
        if spawn:
            program = _literal_program(node.args[0])
            if program and not os.path.isabs(program) and os.sep not in program and "/" not in program:
                found.append((node.lineno, program))
    return found


def _sources(package_dir: Path) -> list[Path]:
    return [
        p for p in sorted(package_dir.rglob("*.py"))
        if not _SKIP_DIRS.intersection(p.relative_to(package_dir).parts)
    ]


def diagnose(package_dir: Path) -> dict[str, Any]:
    manifest = json.loads((package_dir / "plugin.json").read_text(encoding="utf-8-sig"))
    plugin_id = str(manifest.get("id") or package_dir.name)
    host_driver = "host_driver" in (manifest.get("capabilities") or [])
    sandbox_path = minimal_path()
    env = build_child_env({}, temp_dir=scoped_tmp_dir(f"plugin_{plugin_id}"), host_driver=host_driver)
    missing: list[dict[str, Any]] = []
    for path in _sources(package_dir):
        for line, program in find_tool_calls(path.read_text(encoding="utf-8", errors="replace")):
            if shutil.which(program, path=sandbox_path) is None:
                missing.append({
                    "file": path.relative_to(package_dir).as_posix(),
                    "line": line,
                    "program": program,
                    "on_your_path": shutil.which(program) is not None,
                })
    home_key = "USERPROFILE" if os.name == "nt" else "HOME"
    return {
        "plugin_id": plugin_id,
        "host_driver": host_driver,
        "sandbox": {
            "PATH": env.get("PATH", ""),
            "TEMP": env.get("TEMP", ""),
            home_key: env.get(home_key, "(unset)"),
        },
        "missing_tools": missing,
    }


def _advice(report: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if report["missing_tools"]:
        if report["host_driver"]:
            lines.append(
                f"resolve these against the `{HOST_ENV}.path` value from plugin.init "
                "(shutil.which(name, path=...)); the process PATH stays reduced"
            )
        else:
            lines.append(
                "these will not resolve under the host: ship the tool with the plugin, "
                "call it by absolute path from settings, or do the work in Python"
            )
    lines.append(
        "HOME/USERPROFILE is scoped under the host but real under `run`: persist "
        "state in the data_dir from plugin.init, never under ~"
    )
    return lines


def run_doctor(package_dir: Path, *, json_output: bool = False) -> int:
    package_dir = package_dir.resolve()
    if not (package_dir / "plugin.json").is_file():
        print(f"error: no plugin.json in {package_dir}", file=sys.stderr)
        return 2
    report = diagnose(package_dir)
    report["advice"] = _advice(report)
    if json_output:
        print(json.dumps(report, ensure_ascii=False))
        return 1 if report["missing_tools"] else 0
    print(f"doctor {report['plugin_id']}  host_driver={report['host_driver']}")
    print("under the host the plugin process sees:")
    for key, value in report["sandbox"].items():
        print(f"  {key} = {value}")
    if report["host_driver"]:
        print(f"  plugin.init carries {HOST_ENV} = {{home, temp, path}} with the real values")
    if report["missing_tools"]:
        print("host tools invoked by bare name that the sandbox PATH will not resolve:")
        for item in report["missing_tools"]:
            mark = "found on your PATH" if item["on_your_path"] else "not installed here either"
            print(f"  {item['file']}:{item['line']}  {item['program']}  ({mark})")
    else:
        print("no bare-name host tool calls that the sandbox PATH misses")
    for line in report["advice"]:
        print(f"note: {line}")
    return 1 if report["missing_tools"] else 0
