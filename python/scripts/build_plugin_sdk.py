"""Build the stitch-plugin-sdk wheel: plugin tooling without the backend.

External plugin authors need `new`, `run`, `check`, `typegen`, `vendor` and
`sign`, not FastAPI, litellm or patchright. This script stages the tooling
plus the light ``autoreg.plugin`` runtime it imports into a standalone
project and builds a wheel with a ``stitch-plugin`` console script. Nothing
is published: the wheel lands in ``--out`` (default ``python/dist``).

    python scripts/build_plugin_sdk.py [--out DIR] [--stage-only]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PYTHON_DIR = Path(__file__).resolve().parents[1]

# Package trees copied whole, and single modules copied with their parent
# packages turned into empty namespaces (the real autoreg/__init__ belongs to
# the registration engine and must not ship).
SDK_TREES = ("stitch_plugin_tools", "autoreg/plugin")
SDK_MODULES = ("autoreg/scenario/schema.py", "autoreg/core/paths.py")

PYPROJECT = """\
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "stitch-plugin-sdk"
version = "{version}"
description = "Stitch Manager plugin SDK: scaffold, run, check, sign service plugins"
requires-python = ">=3.11"
license = {{ text = "MIT" }}
dependencies = ["ruff>=0.4", "pytest>=8", "pytest-timeout>=2"]

[project.optional-dependencies]
publish = ["cryptography>=42.0.0", "httpx>=0.27.0"]

[project.scripts]
stitch-plugin = "stitch_plugin_tools.__main__:main"

[tool.setuptools.packages.find]
where = ["src"]

[tool.setuptools.package-data]
"*" = ["*.json", "*.md", "*.txt", "*.tmpl", "*.d.ts"]
"""


def _version() -> str:
    for line in (PYTHON_DIR / "pyproject.toml").read_text(encoding="utf-8").splitlines():
        if line.startswith("version"):
            return line.split("=", 1)[1].strip().strip('"')
    return "0.0.0"


def _ignore(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n == "__pycache__" or n.endswith(".pyc")}


def stage(dest: Path) -> Path:
    """Lay out the SDK project under ``dest``; return the project dir."""
    src = dest / "src"
    for tree in SDK_TREES:
        shutil.copytree(PYTHON_DIR / tree, src / tree, ignore=_ignore)
    for module in SDK_MODULES:
        target = src / module
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PYTHON_DIR / module, target)
    for pkg in {Path(m).parent for m in (*SDK_TREES, *SDK_MODULES)}:
        for part in (pkg, *pkg.parents):
            init = src / part / "__init__.py"
            if str(part) != "." and not init.exists():
                init.write_text("", encoding="utf-8")
    (dest / "pyproject.toml").write_text(PYPROJECT.format(version=_version()), encoding="utf-8")
    return dest


def build(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stitch-plugin-sdk-") as tmp:
        project = stage(Path(tmp) / "project")
        subprocess.run(
            [sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(out), str(project)],
            check=True,
        )
    wheels = sorted(out.glob("stitch_plugin_sdk-*.whl"), key=lambda p: p.stat().st_mtime)
    return wheels[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=PYTHON_DIR / "dist")
    parser.add_argument("--stage-only", action="store_true", help="stage into --out without building")
    args = parser.parse_args(argv)
    if args.stage_only:
        print(stage(args.out))
        return 0
    print(build(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
