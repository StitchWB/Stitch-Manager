# Service Plugin Cookbook — Practical Recipes

This document is the **recipe collection** for service-plugin authors.
[docs/plugin-authoring.md](plugin-authoring.md) is the contract (command
naming, SPI surface, versioning, pre-publish checklist); this one assumes
the contract and shows how to implement common tasks against it: error
handling, long-running jobs, secrets, logging, params schemas and
typegen, CI, releases, i18n. The protocol reference stays in
[docs/service-plugins.md](service-plugins.md).

All code samples compile against `autoreg.plugin.rpc.RpcPluginServer` as
shipped (vendored copy included; see
[docs/plugin-authoring.md §7.8](plugin-authoring.md)). Where a recipe
needs a handler that calls back into the host, it follows the closure
pattern of [§7.4](plugin-authoring.md).

---

## 1. Error convention: structured failures vs RPC errors

The runtime ships a handler result of the shape
`{"success": false, "error": "..."}` as a **normal JSON-RPC result**.
`RpcPluginServer._send_response` turns a result into an error envelope
only when `result["error"]` is a dict carrying both `code` and
`message` — exactly what the internal `_error()` builder produces. A
string under `"error"` rides through as `result`, so business failures
never become transport errors.

Recipe:

```python
def _handle_sync(params: dict[str, Any]) -> dict[str, Any]:
    profile_id = str(params.get("profileId") or "")
    if not profile_id:
        raise ValueError("profileId is required")  # input validation -> -32603
    try:
        rows = service.fetch(profile_id)           # external call may fail
    except service.UpstreamError as exc:
        return {"success": False, "error": f"upstream rejected sync: {exc}"}
    return {"success": True, "rows": len(rows)}
```

Rules of thumb:

- **Raise** (`ValueError` and friends) for bad input and for bugs. The
  dispatcher catches everything and returns `-32603`; the bridge maps it
  to HTTP 400 ([§7.1](plugin-authoring.md)).
- **Return** `{"success": false, "error": "<human text>"}` for expected
  business outcomes: upstream API rejection, quota exhausted, single-flight
  refusal. The declarative UI renders this shape as an error toast with
  the `error` text ([docs/service-plugins.md §4, Button clicks](service-plugins.md)).
- Never hand-craft `{"error": {"code": ..., "message": ...}}` from a
  handler — that key shape is reserved for the server's own protocol
  errors and will be reinterpreted as a JSON-RPC envelope.

## 2. Long-running commands (jobs)

The host caps every RPC call at ~30s (community/sandbox plugins: 5s),
and a declared `timeoutSeconds` never lifts that cap
([docs/service-plugins.md §2, Timeouts](service-plugins.md)). Work that
can outlive the cap MUST NOT block the handler. The SDK now ships a job
model on `RpcPluginServer`:

```python
server.register_job_commands()  # adds list_jobs / get_job / cancel_job

def _run_import(ctx, payload: bytes) -> dict[str, Any]:
    total = len(payload)
    for offset in range(0, total, 4096):
        if ctx.cancelled:          # cooperative cancellation
            return {"imported": offset}
        chunk = payload[offset:offset + 4096]
        storage.append(chunk)
        ctx.report_progress(min(100, int(100 * (offset + len(chunk)) / total)),
                            f"imported {offset + len(chunk)}/{total}")
    return {"imported": total}

def _handle_start_import(params: dict[str, Any]) -> dict[str, Any]:
    payload = load_payload(params)
    return {"jobId": server.start_job(
        lambda ctx: _run_import(ctx, payload), name="import"
    )}
```

API facts (verified against `python/autoreg/plugin/rpc.py`):

- `start_job(fn, *, name="") -> str` spawns `fn(ctx)` on a daemon
  thread and returns a hex job id immediately. The serve loop stays
  serial; only the handler returns fast.
- `ctx` exposes `job_id`, a `cancelled` property (flipped by
  `cancel_job`, checked cooperatively inside `fn`), and
  `report_progress(percent, message)`.
- Terminal status is decided when `fn` returns: `done` with
  `result` = return value, `cancelled` if `cancelled` was set before
  return, `failed` with `error` = `str(exc)` if it raises. A raising job
  never crashes the plugin.
- `register_job_commands()` registers three commands:
  - `list_jobs` → newest-first array of
    `{jobId, name, status, percent, message, startedAt, finishedAt}`;
  - `get_job` (params `{jobId}`) →
    `{jobId, name, status, percent, message, result, error}`; unknown id
    comes back as a JSON-RPC error;
  - `cancel_job` (params `{jobId}`) → `{ok: bool}`; `ok` is `false` for
    an unknown id or a job that already finished.
- At most 50 finished jobs stay in history (oldest dropped).
- Every `report_progress` emits a `plugin.job_progress` notification
  (`{jobId, percent, message}`). The host client keeps a bounded ring of
  these snapshots and mirrors each one into the structured log ring, so
  progress lands in host logs without extra work.

Declare the job commands you use in `contributions.commands` like any
other command (`readonly: true` for `list_jobs`/`get_job`).

UI note: a declarative `job` node kind is part of the schema vocabulary
(additive revision). Declare it under `contributions.ui` nodes as:

```json
{
  "kind": "job",
  "id": "audit",
  "label": "my-plugin.jobs.audit",
  "start": { "command": "start_audit", "paramsFrom": { "target": "f-target" } },
  "statusCommand": "get_job",
  "cancelCommand": "cancel_job",
  "pollMs": 1000,
  "refreshOnSuccess": true
}
```

The renderer shows a Start action, a progress bar with `percent`/`message`
polled from `statusCommand` (default `get_job`), a Cancel action while
running, and a terminal state block (result JSON, error, or cancelled note).
`start.command` must return `{"jobId": "..."}`; `statusCommand`/`cancelCommand`
default to the commands `register_job_commands()` provides, so a plugin that
uses the built-ins needs only `start`. On terminal `done` the page bumps its
refresh signal so table/card sources reload (`refreshOnSuccess`, default
true). For fully custom flows, poll `plugin.{id}.get_job` with `{jobId}`
yourself and render `percent`/`message` by hand.

## 3. Secrets: the host keyring

Never hand-roll at-rest encryption and never read the host environment
for plugin secrets. Use the `host.secrets.*` reverse RPC from inside a
handler (closure pattern, [§7.4](plugin-authoring.md)); the full contract
is in [§3.4](plugin-authoring.md). Verified against
`python/stitch_backend/domains/plugin_runtime/host_secrets.py`:

```python
def _handle_save_token(params: dict[str, Any]) -> dict[str, Any]:
    result = server.call_host("host.secrets.set", {
        "name": "api_key",
        "value": str(params.get("apiKey", "")),
    })
    return {"saved": result["ok"]}

def _handle_whoami(_params: dict[str, Any]) -> dict[str, Any]:
    entry = server.call_host("host.secrets.get", {"name": "api_key"})
    if entry["value"] is None:
        return {"configured": False}
    return {"configured": True}
```

| Method | Params | Result |
|--------|--------|--------|
| `host.secrets.get` | `{"name": ...}` | `{"name": ..., "value": <str or null>}` — absent name returns `null`, not an error |
| `host.secrets.set` | `{"name": ..., "value": ...}` | `{"ok": true}` |
| `host.secrets.delete` | `{"name": ...}` | `{"ok": true}` — deleting an absent name is not an error |
| `host.secrets.list` | `{}` | `{"names": [...]}` — names only, sorted, never values |

Constraints enforced host-side:

- `name` must fully match `[A-Za-z0-9_.-]{1,64}`; `value` must be a
  string of at most 64 KiB UTF-8. Violations raise `ValueError` in the
  host handler and reach the plugin as a JSON-RPC error — catch
  `RpcCallError` around `call_host` if you want to degrade gracefully.
- Namespace isolation: the plugin identity is bound by the host at
  attach time (a closure over the manifest id, wired in
  `host_attach.attach_rpc`). Request params carry no identity; a forged
  `pluginId` param is ignored. Plugin A cannot read, write, or list
  plugin B's names.
- Values are encrypted with the host's process-wide Fernet key and
  stored outside any plugin's `data_dir`; the plugin never sees the key.
  Each `set`/`delete` writes an audit line with the plugin id and the
  name only.

Playground caveat: `stitch_plugin_tools run` stubs `host.secrets.*` with
a clear error ("secrets stub: not available in run mode"), same
treatment as `engine.oauth.*`. Guard secret calls in dev or accept the
stub error.

## 4. Logging

Two channels reach the host, and they complement each other:

**Structured entries.** `server.log(level, message, **extra)` emits a
`plugin.log` JSON-RPC notification with params
`{level, message, timestamp, ...extra}`. The host client pushes each
entry into a per-host ring buffer surfaced in plugin monitoring
(`structured_tail` in health entries, admin log endpoint).

```python
server.log("info", "synced", profile_id=profile_id, count=3)
server.log("warning", "rate limited, backing off", retry_after_s=30)
```

`level` is free-form (conventionally `debug`/`info`/`warning`/`error`);
`extra` keys merge into the params and arrive under `extra` on the host
side. Timestamps are ISO 8601 UTC, added by the SDK.

**stderr.** Plain `print(..., file=sys.stderr)` and uncaught tracebacks
now land in the host Logs page as activity-log entries with source
`plugin:<id>` (`host_logs.py` pumps the child stderr ring,
`plugin_ingest.py` persists each line). Ingestion is rate-limited to
~200 lines/min per plugin; beyond that the host drops lines and emits a
single truncation marker
("plugin stderr rate limit exceeded, logs truncated"). A line containing
`error` or `traceback` (case-insensitive) is ingested at error level,
everything else at info.

Recipe: use `server.log` for anything the user or an admin should filter
by level or read as data; use stderr for diagnostics and crash evidence.
Do not route high-volume output through either — the rate limiter exists
to protect the log store, not to be leaned on.

## 5. Params schemas, typegen, validate

Declare command params in the manifest so tooling can cross-check them
and generate types. Schema (validated by
`autoreg.plugin.manifest._validate_command_params`):

```json
{
  "contributions": {
    "commands": [
      {
        "name": "create_notebook",
        "readonly": false,
        "params": {
          "title":   {"type": "string", "required": true},
          "source":  {"type": "string"},
          "options": {"type": "object"},
          "depth":   {"type": "number", "required": false}
        }
      }
    ]
  }
}
```

- `type` must be one of `string`, `number`, `boolean`, `object`, `array`.
- `required` is optional and must be a boolean when present.
- Unknown keys inside a param entry are ignored (forward compat);
  absent `params` is fine (backward compat).

**`stitch_plugin_tools validate .`** runs the manifest schema check plus
the UI contribution cross-checks (`ui_manifest.lint_contributions`):
referenced commands are declared, every referenced label/placeholder/
empty/hint/confirm i18n key resolves in BOTH the `ru` and `en` bundles,
`button.paramsFrom` targets exist on the page. Findings print one per
line on stderr and exit 1; warnings (e.g. a `paramsFromRow` target that
is not a declared column) never block. Clean run prints
`manifest OK: <id>@<version>, N checks passed`.

**`stitch_plugin_tools typegen .`** reads `commands[].params` and writes
two files into the plugin module dir:

- `_types.py` — one `TypedDict` per command with params
  (`CreateNotebookParams`), `Required[...]`/`NotRequired[...]` wrappers,
  Python types mapped `string→str`, `number→int | float`,
  `boolean→bool`, `object→Dict[str, Any]`, `array→List[Any]`;
- `ui-types.d.ts` — one `export interface <Name>Params` per command
  (`string`, `number`, `boolean`, `Record<string, unknown>`,
  `unknown[]`, optional params marked `?`).

Both carry a `_generated_by: stitch_plugin_tools typegen v1` marker. The
output is deterministic (reruns byte-identical), and typegen refuses
(rc 2) to overwrite an existing file whose marker is missing — delete
the file to regenerate after hand-editing. Handlers can then annotate
against the generated dicts:

```python
from ._types import CreateNotebookParams

def _handle_create_notebook(params: CreateNotebookParams) -> dict[str, Any]:
    title = params.get("title", "")
    if not title:
        raise ValueError("title is required")
    ...
```

Run `validate` whenever `plugin.json` changes and `typegen` whenever
params schemas change; keep both files committed.

## 6. CI for your plugin

The template repo ([StitchWB/stitch-plugin-template](https://github.com/StitchWB/stitch-plugin-template))
ships `.github/workflows/ci.yml` that runs three steps on push/PR:

1. `ruff check . --extend-exclude "_vendor"` — the vendored server is
   excluded because it is regenerated, not authored.
2. An inline manifest check — parses `plugin.json` and asserts the
   required fields (`schema`, `id`, `name`, `version`, `kind`, `entry`),
   `kind == "service"`, and a non-empty `entry.module`.
3. `python -m pytest tests/ -q --timeout=60` — the starter test drives
   the raw JSON-RPC line protocol (init → ping → command → shutdown)
   with no host dependency; copy the pattern for your commands.

Local loop, in order:

```bash
python -m stitch_plugin_tools validate .        # manifest + UI cross-checks
python -m stitch_plugin_tools manifest-lint './plugin.json'  # UI gate alone (CI-style)
python -m stitch_plugin_tools test .            # pytest via the venv
python -m stitch_plugin_tools check . --json    # every gate + gate document (verify is an alias)
python -m stitch_plugin_tools run .             # interactive REPL; run . <cmd> --json for one-shot
```

`manifest-lint` takes paths or globs of `plugin.json` files and is what
the hub runs across `plugins-src/*/plugin.json`; `validate` is the
per-package superset (§5).

## 7. Release flow

Full contract in [docs/service-plugins.md §9](service-plugins.md) and
[docs/plugin-authoring.md §6](plugin-authoring.md); the operational
sequence:

1. **Keygen outside the package.** Generate the ed25519 pair once into a
   directory that is NOT inside the package tree (packs exclude `keys/`
   and `*.key` and warn at pack time, but a sibling directory keeps the
   source clean anyway):

   ```bash
   python -m stitch_plugin_tools keygen --out ../my-plugin-keys/
   ```

2. **Sign.** `sign` walks the whole package dir and hashes every file:

   ```bash
   python -m stitch_plugin_tools sign . --key ../my-plugin-keys/private.key
   ```

   Unsigned packages load only in dev mode; the cache always requires a
   valid `ed25519:` signature.

3. **Dry-run the gates.** Locally, only ever with `--dry-run` — it packs
   and runs the real publish gates (marketplace metadata, UI
   contributions, env-file refusal) with no server contact and no keys:

   ```bash
   python -m stitch_plugin_tools publish-all --dry-run
   ```

   Live publishing from a workstation is forbidden: local artifacts miss
   the CI build steps (compiled providers, watermarked engine-pack
   variants) and would overwrite server rows with source builds.

4. **Farm workflow with a pinned version.** Official release goes through
   the stitch-ci farm, and the dispatch default (CalVer) would create a
   NEW version instead of upserting yours — always pin the semver from
   the canonical manifest:

   ```bash
   gh workflow run publish-service-plugins.yml --repo StitchWB/stitch-ci -f version=1.2.3
   ```

   Signing/publish secrets (`STITCH_SIGNING_KEY`, `STITCH_PUBLISH_URL`,
   `STITCH_ADMIN_KEY`) live on the farm, never in the plugin repo.

Remember the version rule from [§5.1](plugin-authoring.md): bump
`version` on every shipped change, since the loader picks the newest
semver from cache and an unbumped build is silently ignored.

## 8. i18n

Translation bundles live in `contributions.i18n`, keyed by locale, with
all keys **nested under the plugin id**:

```json
{
  "i18n": {
    "ru": {"my-plugin": {"title": "Мой плагин", "echo": {"btn": "Повторить"}}},
    "en": {"my-plugin": {"title": "My Plugin",  "echo": {"btn": "Echo"}}}
  }
}
```

The frontend resolves `t("plugin.{id}.{key}")` by walking the dot-path
through the nested bundle, so `plugin.my-plugin.my-plugin.echo.btn`
walks `bundle["my-plugin"]["echo"]["btn"]`. Flat keys
(`"my-plugin.echo.btn"` as a literal string key) never resolve — the
resolver treats each path segment as a separate object key. Missing keys
return the key string as-is (no crash).

Coverage is mechanically enforced: `validate` (§5) fails the build when
any referenced label, placeholder, empty, hint, confirm, column label,
tab label, or page title does not resolve in BOTH the `ru` and `en`
bundles, and flags declared-but-unreferenced keys as dead (except for
`core_page` plugins, whose React page owns those keys). Add every new
string to both locales in the same commit that references it.

Full resolution semantics: [docs/service-plugins.md §5](service-plugins.md).

## 9. Обёртка чужого репозитория (`wrap`)

`wrap <local-dir>` собирает сервисный плагин вокруг существующего
репозитория и записывает в манифест `upstream: {path, runtime}` —
провенанс исходника. Лицензия обёрнутого репозитория берётся из
`scripts/upstream_mirrors.json`: при `license: none` (all rights reserved)
код можно только читать и переписывать нативно, вендорить нельзя.
`classify` поле `upstream` не читает: обёрнутый пакет вне дерева хаба он
классифицирует по `kind` манифеста и содержимому файлов — P0-сигнатуры
дают `prohibited`, `kind=provider` даёт `method`/gated, иначе пакет идёт
как open-core/public. P1 — это путевая зона (`autoreg/providers`,
`captcha`, engine-pack), к внешнему обёрнутому репозиторию она не
применяется.
См. [docs/PUBLICATION-POLICY.md](PUBLICATION-POLICY.md).
