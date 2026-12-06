"""Per-gate runners for the plugin dev loop (``check`` / ``verify``).

Each runner returns a gate dict ``{"name", "status", "blocking", "findings"}``
(plus an optional ``reason`` for a skipped gate); ``status`` is one of
``pass`` / ``fail`` / ``warn`` / ``skipped``.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from autoreg.plugin.manifest import MANIFEST_FILENAME
from stitch_plugin_tools import classify

CATALOG_FILENAME = "catalog.json"

_HUB_PYTHON = Path(__file__).resolve().parents[1]
_MAX_FINDING_CHARS = 2000

# Canonical plugin lint rules for packages that carry no ruff config of their own.
_RUFF_CONFIG = (
    "lint.select=['E','F','W','I','N','UP','B','C4']\n"
    "lint.ignore=['E501','B008']"
)


# Correctness floor applied on top of a plugin's own ruff config: syntax errors
# and undefined names. Style is the plugin's call, these are not.
_RUFF_FLOOR = "E9,F63,F7,F82"

TIERS = ("fast", "full")
# fast - the developer's inner loop (unit); full - publication and the farm.
_TIER_TIMEOUT = {"fast": 300, "full": 1800}
_FAST_MARKERS = "not integration and not e2e and not slow"


def _tail(text: str) -> str:
    text = text.strip()
    if len(text) <= _MAX_FINDING_CHARS:
        return text
    return "…" + text[-_MAX_FINDING_CHARS:]


def _subprocess_gate(
    name: str,
    argv: list[str],
    *,
    blocking: bool,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 600,
) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            "name": name,
            "status": "fail",
            "blocking": blocking,
            "findings": [
                {"code": f"{name}.timeout", "message": f"{name} timed out after {timeout}s"}
            ],
        }
    except OSError as exc:
        return {
            "name": name,
            "status": "fail",
            "blocking": blocking,
            "findings": [{"code": f"{name}.error", "message": str(exc)}],
        }
    if proc.returncode == 0:
        return {"name": name, "status": "pass", "blocking": blocking, "findings": []}
    return {
        "name": name,
        "status": "fail",
        "blocking": blocking,
        "findings": [
            {"code": f"{name}.failed", "message": _tail(proc.stdout + proc.stderr)}
        ],
    }


def plugin_ruff_config(package_dir: Path) -> Path | None:
    """The package's own ruff config, if it carries one."""
    for name in ("ruff.toml", ".ruff.toml"):
        if (package_dir / name).is_file():
            return package_dir / name
    pyproject = package_dir / "pyproject.toml"
    try:
        text = pyproject.read_text(encoding="utf-8")
    except OSError:
        return None
    return pyproject if "[tool.ruff" in text else None


def ruff_gate(package_dir: Path) -> dict[str, Any]:
    """Lint with the plugin's own config when it has one, canonical otherwise.

    One contract for the plugin's CI and the hub `check`: a package that
    declares its rules is judged by them plus the correctness floor, so
    "green locally, red in the hub" cannot happen on style alone.
    """
    argv = [sys.executable, "-m", "ruff", "check", str(package_dir), "--extend-exclude", "_vendor"]
    own = plugin_ruff_config(package_dir)
    if own is None:
        argv += ["--config", _RUFF_CONFIG]
    else:
        argv += ["--config", str(own), "--extend-select", _RUFF_FLOOR]
    gate = _subprocess_gate("ruff", argv, blocking=True, cwd=package_dir)
    gate["config"] = own.name if own is not None else "canonical"
    return gate


def manifest_lint_gate(package_dir: Path) -> dict[str, Any]:
    return _subprocess_gate(
        "manifest-lint",
        [
            sys.executable,
            "-m",
            "stitch_plugin_tools",
            "manifest-lint",
            str(package_dir / MANIFEST_FILENAME),
        ],
        blocking=True,
    )


def pytest_argv(tests_dir: Path, tier: str) -> list[str]:
    """pytest invocation for a tier.

    fast: tests/unit when the package splits its suite, otherwise everything
    not marked integration/e2e/slow. full: the whole suite except tests/e2e,
    which needs a live environment and is never a gate.
    """
    argv = [sys.executable, "-m", "pytest", "-q"]
    if tier == "fast":
        unit = tests_dir / "unit"
        if unit.is_dir():
            return [*argv, str(unit)]
        return [*argv, str(tests_dir), "-m", _FAST_MARKERS]
    argv.append(str(tests_dir))
    if (tests_dir / "e2e").is_dir():
        argv += ["--ignore", str(tests_dir / "e2e")]
    return argv


def pytest_gate(package_dir: Path, *, provider: bool, tier: str = "fast") -> dict[str, Any]:
    tests_dir = package_dir / "tests"
    if not tests_dir.is_dir():
        return {
            "name": "pytest",
            "status": "skipped",
            "blocking": True,
            "findings": [],
            "reason": "no tests/ directory",
        }
    env = None
    if provider:
        # provider tests import autoreg; the hub python/ dir is not on the child's sys.path.
        env = dict(os.environ)
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(_HUB_PYTHON) + (
            os.pathsep + existing if existing else ""
        )
    if tier not in TIERS:
        raise ValueError(f"unknown test tier {tier!r}; expected one of {TIERS}")
    argv = pytest_argv(tests_dir, tier)
    try:
        import pytest_timeout
    except ImportError:
        pytest_timeout = None
    if pytest_timeout is not None:
        argv.append("--timeout=60")
    gate = _subprocess_gate(
        "pytest",
        argv,
        blocking=True,
        cwd=package_dir,
        env=env,
        timeout=_TIER_TIMEOUT[tier],
    )
    gate["tier"] = tier
    if gate["status"] == "fail" and tier == "fast" and _nothing_collected(gate):
        # no unit dir and no unmarked tests: an empty selection is not a failure
        return {**gate, "status": "skipped", "findings": [], "reason": "no fast-tier tests"}
    return gate


def _nothing_collected(gate: dict[str, Any]) -> bool:
    text = " ".join(str(f.get("message", "")) for f in gate.get("findings", []))
    return "no tests ran" in text or ("deselected" in text and " passed" not in text)


def typegen_drift_gate(package_dir: Path) -> dict[str, Any]:
    from stitch_plugin_tools.typegen import run_typegen
    from stitch_plugin_tools.upgrade import _package_module_dir

    if _package_module_dir(package_dir) is None:
        return {
            "name": "typegen-drift",
            "status": "skipped",
            "blocking": False,
            "findings": [],
            "reason": "no Python module dir",
        }
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = run_typegen(package_dir, check=True)
    if rc == 0:
        return {
            "name": "typegen-drift",
            "status": "pass",
            "blocking": False,
            "findings": [],
        }
    return {
        "name": "typegen-drift",
        "status": "warn",
        "blocking": False,
        "findings": [
            {"code": "typegen.drift", "message": _tail(err.getvalue() or out.getvalue())}
        ],
    }


def vendor_drift_gate(package_dir: Path) -> dict[str, Any]:
    from stitch_plugin_tools.upgrade import _package_module_dir
    from stitch_plugin_tools.vendoring import (
        vendored_helpers_matches_canonical,
        vendored_matches_canonical,
    )

    module_dir = _package_module_dir(package_dir)
    if module_dir is None:
        return {
            "name": "vendor-drift",
            "status": "skipped",
            "blocking": False,
            "findings": [],
            "reason": "no Python module dir",
        }
    findings: list[dict[str, Any]] = []
    if not vendored_matches_canonical(module_dir):
        findings.append({
            "code": "vendor.rpc_server_drift",
            "message": (
                "vendored _vendor/rpc_server.py drifts from canonical; run "
                "`python -m stitch_plugin_tools vendor <pkg>`"
            ),
        })
    if not vendored_helpers_matches_canonical(module_dir):
        findings.append({
            "code": "vendor.plugin_helpers_drift",
            "message": (
                "vendored _vendor/plugin_helpers.py drifts from canonical; run "
                "`python -m stitch_plugin_tools vendor <pkg>`"
            ),
        })
    return {
        "name": "vendor-drift",
        "status": "warn" if findings else "pass",
        "blocking": False,
        "findings": findings,
    }


def catalog_lint_gate(package_dir: Path) -> dict[str, Any]:
    catalog_path = package_dir / CATALOG_FILENAME
    if not catalog_path.is_file():
        return {
            "name": "catalog-lint",
            "status": "fail",
            "blocking": True,
            "findings": [
                {"code": "catalog.missing", "message": f"requires a {catalog_path}"}
            ],
        }
    return _subprocess_gate(
        "catalog-lint",
        [sys.executable, "-m", "stitch_plugin_tools", "catalog-lint", str(catalog_path)],
        blocking=True,
    )


def _run_classify(package_dir: Path) -> tuple[dict | None, str]:
    """Run classify as a live subprocess; return (verdict, stderr)."""
    proc = subprocess.run(
        [sys.executable, "-m", "stitch_plugin_tools", "classify", str(package_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    verdict: dict | None = None
    if proc.returncode == 0:
        try:
            parsed = json.loads(proc.stdout.strip())
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            verdict = parsed
    return verdict, proc.stderr.strip()


def classify_gate(package_dir: Path) -> tuple[dict[str, Any], dict | None, bool]:
    """Return (gate, verdict, cannot_classify)."""
    if not classify.zone_rules_available():
        gate = {
            "name": "classify", "status": "skipped", "blocking": True,
            "findings": [], "reason": "hub-only on public checkout",
        }
        return gate, None, False
    verdict, stderr = _run_classify(package_dir)
    if verdict is None:
        gate = {
            "name": "classify", "status": "fail", "blocking": True,
            "findings": [{"code": "classify.error", "message": stderr or "no verdict"}],
        }
        return gate, None, True
    if verdict.get("class") == "prohibited":
        gate = {
            "name": "classify", "status": "fail", "blocking": True,
            "findings": [
                {"code": "classify.prohibited", "message": verdict.get("reason", "")}
            ],
        }
        return gate, verdict, False
    gate = {"name": "classify", "status": "pass", "blocking": True, "findings": []}
    return gate, verdict, False
