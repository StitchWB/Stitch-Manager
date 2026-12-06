from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from stitch_plugin_tools import gate_runners as gr

if TYPE_CHECKING:
    from pathlib import Path


def _pkg(tmp_path: Path, pyproject: str | None = None) -> Path:
    pkg = tmp_path / "pkg"
    (pkg / "mod").mkdir(parents=True)
    # W292: no trailing newline. Canonical rules select W, a plugin may not.
    (pkg / "mod" / "__init__.py").write_text("x = 1", encoding="utf-8")
    if pyproject is not None:
        (pkg / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return pkg


def test_plugin_ruff_config_detection(tmp_path: Path) -> None:
    assert gr.plugin_ruff_config(_pkg(tmp_path)) is None
    pkg = tmp_path / "pkg"
    (pkg / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    assert gr.plugin_ruff_config(pkg) is None
    (pkg / "ruff.toml").write_text("line-length = 100\n", encoding="utf-8")
    assert gr.plugin_ruff_config(pkg) == pkg / "ruff.toml"


def test_canonical_rules_without_own_config(tmp_path: Path) -> None:
    gate = gr.ruff_gate(_pkg(tmp_path))
    assert gate["config"] == "canonical"
    assert gate["status"] == "fail"


def test_own_config_is_respected(tmp_path: Path) -> None:
    pkg = _pkg(tmp_path, '[tool.ruff.lint]\nselect = ["E", "F"]\n')
    gate = gr.ruff_gate(pkg)
    assert gate["config"] == "pyproject.toml"
    assert gate["status"] == "pass", gate["findings"]


def test_floor_survives_own_config(tmp_path: Path) -> None:
    pkg = _pkg(tmp_path, '[tool.ruff.lint]\nselect = ["E501"]\n')
    (pkg / "mod" / "bad.py").write_text("print(undefined_name)\n", encoding="utf-8")
    gate = gr.ruff_gate(pkg)
    assert gate["status"] == "fail"
    assert "F821" in gate["findings"][0]["message"]


def test_fast_tier_prefers_unit_dir(tmp_path: Path) -> None:
    (tmp_path / "unit").mkdir()
    argv = gr.pytest_argv(tmp_path, "fast")
    assert argv[-1] == str(tmp_path / "unit")
    assert "not integration and not e2e and not slow" not in argv


def test_fast_tier_uses_markers_without_unit_dir(tmp_path: Path) -> None:
    argv = gr.pytest_argv(tmp_path, "fast")
    assert argv[-2:] == ["-m", "not integration and not e2e and not slow"]


def test_full_tier_skips_e2e(tmp_path: Path) -> None:
    (tmp_path / "e2e").mkdir()
    argv = gr.pytest_argv(tmp_path, "full")
    assert argv[-2:] == ["--ignore", str(tmp_path / "e2e")]
    assert str(tmp_path) in argv


def test_unknown_tier_rejected(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    with pytest.raises(ValueError):
        gr.pytest_gate(tmp_path, provider=False, tier="nightly")


def test_fast_tier_runs_only_unit(tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    (tests / "unit").mkdir(parents=True)
    (tests / "integration").mkdir()
    (tests / "unit" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (tests / "integration" / "test_boom.py").write_text(
        "def test_boom():\n    raise SystemExit(1)\n", encoding="utf-8"
    )
    assert gr.pytest_gate(tmp_path, provider=False, tier="fast")["status"] == "pass"
    assert gr.pytest_gate(tmp_path, provider=False, tier="full")["status"] == "fail"


def test_fast_tier_empty_selection_is_skipped(tmp_path: Path) -> None:
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_slow.py").write_text(
        "import pytest\n\n@pytest.mark.integration\ndef test_x():\n    assert True\n",
        encoding="utf-8",
    )
    gate = gr.pytest_gate(tmp_path, provider=False, tier="fast")
    assert gate["status"] == "skipped", gate


def test_check_cli_exposes_tier() -> None:
    from stitch_plugin_tools.cli_parsers import _build_parser

    args = _build_parser().parse_args(["check", ".", "--tier", "full"])
    assert args.tier == "full"
    assert _build_parser().parse_args(["check"]).tier == "fast"
