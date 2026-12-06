"""Regression tests for the template-repo overlay composition.

The GitHub template repo is the entry point for external plugin
developers.  Its AGENTS.md must carry the byte-stable canonical block
(so `upgrade` can refresh it in every derived repo) and must not leak
machine-local facts; its skill overlay must stay public-safe.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from stitch_plugin_tools.agents_md import canonical_section
from stitch_plugin_tools.template_sync import sync_template

if TYPE_CHECKING:
    from pathlib import Path


def test_template_agents_md_contains_canonical_block(tmp_path: Path) -> None:
    out = sync_template(tmp_path / "template")
    text = (out / "AGENTS.md").read_text(encoding="utf-8")
    assert canonical_section() in text


def test_template_agents_md_has_no_machine_local_facts(tmp_path: Path) -> None:
    out = sync_template(tmp_path / "template")
    text = (out / "AGENTS.md").read_text(encoding="utf-8")
    assert "D:\\" not in text
    assert "IDE-Account-Manager" not in text
    assert "this machine" not in text


def test_template_agents_md_keeps_publish_lane_facts(tmp_path: Path) -> None:
    out = sync_template(tmp_path / "template")
    text = (out / "AGENTS.md").read_text(encoding="utf-8")
    assert "publish --dry-run" in text
    assert "publish-service-plugins.yml" in text
    assert "kind=service" in text


def test_template_skill_is_public_safe(tmp_path: Path) -> None:
    out = sync_template(tmp_path / "template")
    skill = (out / ".opencode" / "skills" / "stitch-plugin" / "SKILL.md").read_text(encoding="utf-8")
    assert "stitch-provider" not in skill  # no closed-zone repo names
    assert "Publish service plugins" in skill
    assert "manifest-lint" in skill
    assert "check ." in skill
    assert "stitch_plugin_tools verify" not in skill  # superseded by check


def test_scaffold_is_clean_under_stock_ruff(tmp_path):
    """Fresh scaffold must pass `ruff check` with default rules — the template
    repo CI lints exactly that way, and every repo created from the template
    starts with that CI."""
    import shutil
    import subprocess

    from stitch_plugin_tools.scaffold import scaffold_service_plugin

    out = tmp_path / "demo"
    scaffold_service_plugin(out, plugin_id="demo")
    ruff = shutil.which("ruff")
    if ruff is None:
        pytest.skip("ruff not on PATH")
    proc = subprocess.run(
        [ruff, "check", ".", "--extend-exclude", "_vendor", "--isolated"],
        cwd=str(out),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
