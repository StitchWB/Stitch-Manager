"""Regression tests for the canonical AGENTS.md machinery.

The canonical block is the distribution channel that reaches coding
agents of external plugin developers: scaffold writes it into every new
repo, ``upgrade`` refreshes the marked section in existing repos and
creates the file when missing.  These tests pin the contract: byte
stability, drift repair, author-content preservation and the merge path
for hand-written AGENTS.md files.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from stitch_plugin_tools.agents_md import (
    CANONICAL_BEGIN,
    CANONICAL_END,
    canonical_section,
    refresh_agents_md,
    render_full_file,
)
from stitch_plugin_tools.scaffold import scaffold_service_plugin
from stitch_plugin_tools.upgrade import upgrade_package
from stitch_plugin_tools.upgrade_regions import CREATABLE_REGIONS, REGION_REGISTRY

if TYPE_CHECKING:
    from pathlib import Path


def _scaffold(tmp_path: Path) -> Path:
    return scaffold_service_plugin(tmp_path / "pkg", plugin_id="agents-test", name="Agents Test")


def _agents_result(report):
    matches = [r for r in report.results if r.region == "agents-md"]
    assert matches, "agents-md region did not run"
    return matches[0]


def test_region_registered_and_creatable() -> None:
    names = [name for name, rel, _ in REGION_REGISTRY]
    assert "agents-md" in names
    assert "agents-md" in CREATABLE_REGIONS
    rels = [rel for name, rel, _ in REGION_REGISTRY if name == "agents-md"]
    assert rels == ["AGENTS.md"]


def test_canonical_section_is_bracketed_by_markers() -> None:
    section = canonical_section()
    assert section.startswith(CANONICAL_BEGIN)
    assert section.rstrip().endswith(CANONICAL_END)


def test_scaffold_writes_agents_md(tmp_path: Path) -> None:
    out = _scaffold(tmp_path)
    text = (out / "AGENTS.md").read_text(encoding="utf-8")
    assert CANONICAL_BEGIN in text
    assert canonical_section() in text
    assert "host_env" in text
    assert "stdout is the JSON-RPC wire" in text


def test_refresh_is_byte_stable_on_fresh_file() -> None:
    new_text, note = refresh_agents_md(render_full_file())
    assert new_text is None
    assert "current" in note


def test_empty_input_produces_full_file() -> None:
    new_text, note = refresh_agents_md("")
    assert new_text == render_full_file()
    assert "created" in note


def test_drifted_block_is_restored(tmp_path: Path) -> None:
    out = _scaffold(tmp_path)
    path = out / "AGENTS.md"
    drifted = path.read_text(encoding="utf-8").replace("Never `print()`", "Always print()")
    path.write_text(drifted, encoding="utf-8")
    report = upgrade_package(out, apply=True)
    assert report.status == "applied"
    assert "Never `print()`" in path.read_text(encoding="utf-8")
    assert _agents_result(report).changed


def test_author_content_outside_markers_survives(tmp_path: Path) -> None:
    out = _scaffold(tmp_path)
    path = out / "AGENTS.md"
    path.write_text(
        path.read_text(encoding="utf-8") + "\n## Our deploy runbook\n\nauthor bytes\n",
        encoding="utf-8",
    )
    upgrade_package(out, apply=True)
    assert "author bytes" in path.read_text(encoding="utf-8")


def test_markerless_file_is_merged_not_clobbered(tmp_path: Path) -> None:
    out = _scaffold(tmp_path)
    path = out / "AGENTS.md"
    path.write_text("# AGENTS.md\n\nhand-written operational notes\n", encoding="utf-8")
    report = upgrade_package(out, apply=True)
    text = path.read_text(encoding="utf-8")
    assert "hand-written operational notes" in text
    assert canonical_section() in text
    assert "appended" in _agents_result(report).note


def test_missing_file_is_created(tmp_path: Path) -> None:
    out = _scaffold(tmp_path)
    path = out / "AGENTS.md"
    path.unlink()
    report = upgrade_package(out, apply=True)
    assert path.is_file()
    assert canonical_section() in path.read_text(encoding="utf-8")
    assert "created" in _agents_result(report).note


def test_preview_does_not_modify_the_file(tmp_path: Path) -> None:
    out = _scaffold(tmp_path)
    path = out / "AGENTS.md"
    path.unlink()
    report = upgrade_package(out)
    assert not path.exists()
    assert report.status == "preview"
    assert report.diff_path is not None and report.diff_path.is_file()
    diff = report.diff_path.read_text(encoding="utf-8")
    assert "AGENTS.md" in diff
    report.diff_path.unlink()


def test_unpaired_marker_is_left_alone() -> None:
    broken = f"# AGENTS.md\n\n{CANONICAL_BEGIN}\nno end marker\n"
    new_text, note = refresh_agents_md(broken)
    assert new_text is None
    assert "unpaired" in note
