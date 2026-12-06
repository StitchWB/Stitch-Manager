"""Canonical AGENTS.md guidance block for service plugins.

The block between the ``stitch-canonical`` markers is byte-stable across
every service-plugin repository: ``scaffold`` writes it, ``upgrade``
refreshes it, and drift is a plain byte-compare.  Author-owned content
lives outside the markers and is never rewritten.

The audience is a coding agent (any vendor) dropped into the plugin
repository: AGENTS.md is the only guidance file every agent reads
automatically, so the canonical block carries the development loop, the
sandbox contract and the traps that actually bit in production.
"""

from __future__ import annotations

CANONICAL_BEGIN = "<!-- stitch-canonical:begin -->"
CANONICAL_END = "<!-- stitch-canonical:end -->"

#: Canonical body between the markers.  Byte-stable: never parameterize
#: per-plugin values into it, or every repo drifts on first write.
_CANONICAL_BODY = """

## Stitch plugin development

This repository is a Stitch **service plugin**: an out-of-process
subprocess talking to the host over stdio JSON-RPC. The protocol contract
is [docs/service-plugins.md](https://github.com/StitchWB/Stitch-Manager/blob/main/docs/service-plugins.md)
in the Stitch-Manager repo — consult it before changing the manifest,
the RPC surface or the declarative UI.

### Commands

Run from the repository root. `stitch_plugin_tools` must be importable:
`pip install -e python/` inside a Stitch-Manager checkout, or the
`stitch_plugin_sdk` wheel where distributed.

| Command | Purpose |
| --- | --- |
| `python -m stitch_plugin_tools dev .` | Inner loop: sandbox doctor, then a REPL that reloads the plugin when sources change. |
| `python -m stitch_plugin_tools run .` | Spawn the plugin exactly as the host does; `run . <command> --params '<json>'` for a one-shot call. |
| `python -m stitch_plugin_tools check .` | Every dev gate (lint, manifest, fast-tier tests, contract, drift). Must be green before committing. |
| `python -m stitch_plugin_tools check . --tier full` | Whole suite except `tests/e2e` — the shape publication runs. |
| `python -m stitch_plugin_tools doctor .` | What the plugin sees inside the host sandbox; flags host tools the sandboxed PATH cannot resolve. |
| `python -m stitch_plugin_tools test .` | The plugin's own pytest suite. |
| `python -m stitch_plugin_tools upgrade .` | Preview a canonical-region refresh; `--apply` writes. Run after tooling updates instead of hand-editing generated content. |

### The sandbox contract

- The host spawns the plugin with a **reduced PATH**, a **scoped TEMP**
  and a **scoped HOME**. `run` and `dev` reproduce this faithfully: if it
  works there, it works under the host.
- **stdout is the JSON-RPC wire.** Never `print()` in plugin code — write
  diagnostics to stderr (the host surfaces them in the plugin log).
- Persist all plugin state under **`data_dir`** (or the SQLite database
  at `db_path`) from the `plugin.init` handshake. Never in the home
  directory (scoped per-plugin under the host) and never in TEMP: temp
  is disposable, OS cleaners wipe it, and pid/lock files lost there
  corrupt process tracking.
- Never mutate `os.environ["PATH"]`. A plugin granted the `host_driver`
  capability receives `host_env` in `plugin.init` — `{home, temp, path}`
  of the real user. Resolve host tools (`git`, `npm`, `docker`) by
  searching those path entries. Plugins without the capability never see
  the field; older hosts never send it — always `.get("host_env")`.
- Never edit `_vendor/` or anything inside `stitch-canonical` markers:
  `upgrade` regenerates both.

### Tests

- Unit tests must be hermetic — no network, no real machine state, no
  machine-global paths. `check` runs the fast tier by default:
  `tests/unit/` when the suite is split that way, otherwise tests not
  marked `integration` / `e2e` / `slow`. `--tier full` runs everything
  except `tests/e2e`.
- `tests/test_plugin_protocol.py` (generated) drives the raw JSON-RPC
  protocol over stdin/stdout — copy that pattern for new commands.

### Traps (symptom / cause / fix)

| Symptom | Cause | Fix |
| --- | --- | --- |
| Works in a plain shell, fails under the host with a missing tool | The sandbox PATH is reduced | `doctor .` shows the resolution; locate the binary via `host_env.path` (host_driver) or ship it with the plugin |
| Host never receives the response, protocol garbage in logs | Handler printed to stdout | stdout is the wire — print to stderr |
| Plugin state disappears, double instances after a cleanup | State written to TEMP | Move state under `data_dir` |
| `_vendor/` edits keep reverting | The directory is regenerated | Never edit it; run `upgrade` instead |
| `check` red on `typegen-drift` or `vendor-drift` | Generated artifacts are stale | regenerate and commit the result |

### Before committing

1. `python -m stitch_plugin_tools check .` is green.
2. If `plugin.json` changed, the package must be re-signed before
   publishing.
"""


def canonical_section() -> str:
    """The full canonical section including both marker lines."""
    return (
        f"{CANONICAL_BEGIN}\n"
        "<!-- Maintained by stitch_plugin_tools. Do not edit inside these\n"
        "     markers — `python -m stitch_plugin_tools upgrade .` rewrites\n"
        "     this block. Add repo-specific notes outside the markers. -->\n"
        f"{_CANONICAL_BODY}\n"
        f"{CANONICAL_END}\n"
    )


def render_full_file() -> str:
    """A complete AGENTS.md for a freshly scaffolded plugin."""
    return (
        "# AGENTS.md\n\n"
        "Operational guidance for coding agents working in this repository.\n\n"
        f"{canonical_section()}\n"
        "## Project-specific notes\n\n"
        "Add repo-specific operational facts here. Content outside the\n"
        "`stitch-canonical` markers is author-owned: `upgrade` never\n"
        "rewrites it.\n"
    )


def _find_marker_lines(lines: list[str]) -> tuple[int, int]:
    """Line indexes of the begin/end markers, -1 when absent."""
    begin = end = -1
    for idx, line in enumerate(lines):
        if line.strip() == CANONICAL_BEGIN and begin == -1:
            begin = idx
        elif line.strip() == CANONICAL_END and end == -1:
            end = idx
    return begin, end


def refresh_agents_md(text: str) -> tuple[str | None, str]:
    """Region rewrite for ``upgrade``: refresh or merge the canonical block.

    - empty input (file missing) -> the full scaffolded file;
    - markers present -> byte-compare the marked section, swap on drift;
    - no markers -> append the section after the existing content, which
      stays byte-identical (merge path for hand-written AGENTS.md files).
    """
    if text == "":
        return render_full_file(), "AGENTS.md created with the canonical block"

    normalized = text.replace("\r\n", "\n")
    lines = normalized.splitlines(keepends=True)
    begin, end = _find_marker_lines([ln.rstrip("\n") for ln in lines])

    if begin != -1 and end != -1 and end > begin:
        current = "".join(lines[begin : end + 1])
        if current == canonical_section():
            return None, "canonical block already current"
        new_lines = lines[:begin] + [canonical_section()] + lines[end + 1 :]
        return "".join(new_lines), "canonical block refreshed (was drifted)"
    if begin != -1 or end != -1:
        return None, (
            "unpaired stitch-canonical marker — fix manually; refusing to guess"
        )

    separator = "" if normalized.endswith("\n") else "\n"
    merged = normalized + separator + "\n" + canonical_section()
    return merged, "canonical block appended (existing content had no markers)"
