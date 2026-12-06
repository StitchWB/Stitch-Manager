# Service Plugins — Authoring Guide

A **service plugin** is an out-of-process extension that runs as a
subprocess communicating with the Stitch host over stdio JSON-RPC 2.0.
This document is the contract between a plugin author and the host.

> **Scope boundary:** service plugins run in their own process, own
> their own SQLite database, and never write to core tables. The host
> never imports plugin code into the server process. Plugin UI is
> declarative (a fixed schema vocabulary) — no arbitrary JavaScript
> from plugins enters the frontend.

---

## 1. Manifest v2 (`plugin.json`)

A service plugin package is a directory containing a `plugin.json`
manifest with `schema: "stitch.plugin/v2"` and `kind: "service"`.

### Required fields

| Field | Type | Description |
|-------|------|-------------|
| `schema` | `string` | Must be `"stitch.plugin/v2"`. |
| `id` | `string` | Plugin id. Charset `[A-Za-z0-9_-]` (no dots, no path separators). Used in namespaced commands `plugin.{id}.{cmd}`. |
| `name` | `string` | Human-readable name. |
| `version` | `string` | Semver 2.0.0 (`MAJOR.MINOR.PATCH`). |
| `service` | `string` | Canonical service identifier (usually same as `id`). |
| `kind` | `string` | Must be `"service"`. |
| `engine` | `object` | `{min: "<version>", api?: <int>}` — minimum host version + API level. `api` is optional (default `1`, v1 semantics). `min` format depends on `api`: `api >= 2` → semver 2.0.0 (`"0.3.0"`); `api == 1` (or absent) → CalVer `YYYY.MM` (`"2026.08"`). See [Engine gate](#engine-gate) below. |
| `depends` | `string[]` | Plugin ids this plugin depends on (usually `[]`). |
| `entry` | `object` | `{module: "<python_module>"}` — the module spawned as `python -m <module>`. |
| `capabilities` | `string[]` | Host-power declarations for service plugins (usually `[]`). SPI registrations themselves live in `contributions.spi`; legacy inert v1 labels such as `spi.*` remain parseable but grant nothing. See [Host-power capabilities](#host-power-capabilities). |
| `outputs` | `string[]` | Output declarations (usually `[]`). |
| `signature` | `string` | `ed25519:<base64>` signature (empty when unsigned). |

### `contributions` (v2)

The `contributions` object declares the plugin's surface area:

```json
{
  "contributions": {
    "commands": [
      {"name": "health_check", "readonly": true},
      {"name": "create_notebook", "readonly": false}
    ],
    "ui": {
      "kind": "declarative",
      "tabs": [
        {"id": "notebooklm", "label": "NotebookLM", "icon": "BookOpen", "page": "main"}
      ],
      "page": { /* declarative schema — see §4 */ }
    },
    "i18n": {
      "ru": {"notebooklm": {"title": "NotebookLM"}},
      "en": {"notebooklm": {"title": "NotebookLM"}}
    },
    "storage": {
      "sqlite": true,
      "migrations": "raw_sql"
    }
  }
}
```

| Key | Type | Description |
|-----|------|-------------|
| `commands` | `object[]` | Namespaced commands. `name` is the command name (called as `plugin.{id}.{name}`). `readonly` gates write access. `timeoutSeconds?` overrides the per-call timeout for that command (see [Per-command timeout](#per-command-timeout)). |
| `ui` | `object` | UI contribution. `kind` is `"declarative"` (schema-driven) or `"core_page"` (host page binds to plugin commands). |
| `ui.tabs` | `object[]` | Dynamic tabs in the AI Hub. `id`, `label`, `icon` (Lucide icon name), `page` (schema ref). |
| `ui.page` | `object` | Declarative page schema (see §4). Only used when `kind=declarative`. |
| `i18n` | `object` | Translation bundles keyed by locale (`ru`, `en`). Keys are **nested objects** whose string leaves are translations — the FE resolver (`walkBundle`) walks dot-paths through nested objects. Flat keys (e.g. `"myplugin.title"`) never resolve. Labels are i18n key strings resolved via `t("plugin.{id}.{key}")`. |
| `storage` | `object` | Storage declaration. `sqlite: true` enables per-plugin SQLite at `data/plugins/{id}/plugin.db`. `migrations` is `"raw_sql"`, `"alembic"`, or `null`. |

A readonly command named `poll` is treated as a UI heartbeat: its
`plugin.{id}.poll` requests are logged at DEBUG (not INFO), so a page
refreshing on a timer does not flood the access log.

### Settings & environment

There is no generic settings-injection mechanism. Plugins receive
`db_path`, `data_dir`, and `plugin_id` in the `plugin.init` handshake.
Storage-declaring plugins additionally receive `TOKEN_ENCRYPTION_KEY`
via the process environment (so secrets at rest use the same Fernet key
as the core). Any other configuration a plugin needs must be fetched
via its own RPC commands (e.g. reading from its own SQLite database or
requesting values through `call_host` reverse-RPC).

### Extras

Unknown fields are tolerated (tolerant reader) and preserved in
`manifest.extras`. `author` and `description` are forwarded to the
marketplace when publishing.

### Engine gate

The host declares its service-plugin engine version as
`SERVICE_ENGINE_VERSION` (currently `"0.3.0"`). At discovery and sandbox
install, a v2 plugin's `engine.min` is compared against this version
using `semver_sort_key` — a sort key that respects semver 2.0.0
prerelease ordering.

**`engine.api` backward compat:** v1 manifests predate the `engine.api`
field. When `api` is absent, it defaults to `1` (v1 semantics: CalVer
`engine.min`, no semver engine gate at discovery). Present but wrong
type (non-int) → still raises. The resolved `api` level is stored back
into the manifest's `engine` dict so downstream consumers see it
explicitly.

**`engine.min` format per api level:**

| `api` | `min` format | Example | Gate applies? |
|-------|-------------|---------|----------------|
| absent (default `1`) | CalVer `YYYY.MM` | `"2026.08"` | No (v1 data plugins) |
| `1` | CalVer `YYYY.MM` | `"2026.08"` | No (v1 data plugins) |
| `>= 2` | semver 2.0.0 | `"0.3.0"`, `"0.4.0-alpha"` | Yes (v2 service plugins) |

**Prerelease ordering (semver 2.0.0 §11):** the sort key is
`(major, minor, patch, is_release, prerelease_key)` where `is_release`
is `1` for a release and `0` for a prerelease. This means:

| `engine.min` | vs `SERVICE_ENGINE_VERSION` (`"0.3.0"`) | Gate result |
|-------------|------------------------------------------|-------------|
| `"0.3.0"` | equal release | **accepted** (not strictly newer) |
| `"0.2.9"` | lower release | **accepted** |
| `"0.3.0-rc.1"` | same-triple prerelease ≤ release | **accepted** |
| `"0.3.0-alpha"` | same-triple prerelease ≤ release | **accepted** |
| `"0.4.0-alpha"` | higher-triple prerelease > release | **rejected** |
| `"0.4.0"` | higher release | **rejected** |
| malformed | not valid semver | **soft-skip** (never crash) |

The key invariant: a prerelease of the SAME triple (`0.3.0-rc.1`) sorts
BELOW the release of that triple (`0.3.0`), so it is accepted. A
prerelease of a HIGHER triple (`0.4.0-alpha`) still sorts ABOVE the
current release (`0.3.0`) because the major.minor.patch fields dominate,
so it is rejected.

Malformed `engine.min` never crashes discovery or sandbox install — the
gate catches `ValueError` and soft-skips the plugin with a warning log.

---

## 2. RPC Protocol

The host spawns the plugin as `python -m <entry.module>` with
`cwd=<package_dir>` and attaches to stdin/stdout via
`subprocess.Popen` (PIPE handles, process-group isolation).

Communication is **line-delimited JSON-RPC 2.0**: one JSON object per
line on stdin (requests from host) and stdout (responses from plugin).
Malformed lines from the plugin are skipped+logged — they never crash
the host.

### Язык реализации

Протокол не привязан к языку: это построчный JSON-RPC 2.0 поверх stdio,
поэтому сервисный плагин можно написать на любом языке. Вместо
`entry.module` (запуск `python -m <module>`) манифест может объявить
`entry.command` — argv-команду запуска. Python — единственный язык с SDK
(`RpcPluginServer`) и кодовыми гейтами (`check`, `manifest-lint`); для
остальных языков контракт — только этот протокол. См.
[docs/plugin-authoring.md](plugin-authoring.md).

### Methods

| Method | Direction | Params | Result | Description |
|--------|-----------|--------|--------|-------------|
| `plugin.init` | host→plugin | `{engine_api, plugin_id, db_path, data_dir, supported}` (+ `host_env` for `host_driver` plugins) | `{plugin_id, db_path, data_dir, capabilities}` | Handshake. Called once at startup. `engine_api` is the host's engine API level (currently `2`). The plugin stores `db_path` for SQLite access. `supported` / `capabilities` — see [Handshake fields](#handshake-fields). |
| `plugin.call` | host→plugin | `{name: <str>, params: <dict>}` | any | Dispatch a command. `name` matches a `contributions.commands[].name`. Unknown name → JSON-RPC error `-32601`. |
| `plugin.ping` | host→plugin | `{}` | `"pong"` | Health check. Host uses this for liveness. |
| `plugin.shutdown` | host→plugin | `{}` | `null` | Graceful shutdown. Plugin should clean up and exit. |
| `plugin.call` (`_migrate_db`) | host→plugin | `{from_version, to_version}` | `{from_version, to_version}` | Reserved call name. Called after `plugin.init` when `contributions.storage.migrations` is set. The plugin creates/migrates its SQLite tables. |

Two command names are reserved by the host and never reach the plugin
process: `_migrate_db` (storage migrations, above) and `metrics`
(below) - a plugin must not declare either in `contributions.commands`.

### Handshake fields

- **`supported`** (host→plugin, in `plugin.init` params) — the optional
  host features available in this session. The plugin may adapt its
  behavior to their presence but must not hard-require them. Current
  values: `"reverse_rpc"` (the host serves plugin→host `server.call_host`
  requests) and `"caller_identity"` (`plugin.call` params carry
  `caller_user_id`).
- **`capabilities`** (plugin→host, in the `plugin.init` result) — the
  plugin's opt-in features, declared by the plugin itself. Empty list by
  default; e.g. a plugin that uses `server.call_host` declares
  `["reverse_rpc"]`. Do not invent values beyond the contract — unknown
  capabilities are ignored by the host.

The scaffold template's `_handle_init` returns
`{"plugin_id", "db_path", "data_dir", "capabilities": []}` and stores
`supported` in `_Ctx` for later use.

### Host-power capabilities

`capabilities` in a kind=service manifest declares host-mediated powers the
plugin may receive.  This is separate from the `capabilities` list returned in
the `plugin.init` result, which is feature negotiation.  The enforceable keys
are:

| Capability | Host-mediated power |
|------------|---------------------|
| `secrets.read` | Call `host.secrets.get` / `host.secrets.list`; for trusted storage plugins, receive `TOKEN_ENCRYPTION_KEY` for migration-compatible encryption. |
| `secrets.write` | Call `host.secrets.set` / `host.secrets.delete`. |
| `network.outbound` | Call the host OAuth/network broker methods `engine.oauth.start_pkce_flow`, `engine.oauth.start_device_flow`, and `engine.oauth.exchange_code`. |
| `plugin.invoke` | Call `plugin.call_plugin` (still additionally constrained by `depends`). |
| `mail.read` | Register mail-reading SPI providers (`MailInboxSPI`, `EmailVerificationProvider`) so core mail/verification traffic is delegated to the plugin. |
| `process.env` | Receive host-resolved environment/path overrides (for example real-user config locations or resolved CLI paths). |
| `host_driver` | Existing elevated process trust class described below. |
| `storage.read`, `storage.write` | Plugin-private storage baseline.  These are currently implicit for backward compatibility because private SQLite/file storage is benign and the host does not mediate every filesystem byte. |

Dangerous capabilities are fail-closed: an undeclared reverse-RPC method is
rejected at the host RPC broker with a JSON-RPC `-32003` capability error
before handler dispatch.  SPI registration is checked at the same trust
boundary: mail SPIs require `mail.read`, `TotpProvider` requires
`secrets.read`, and OAuth/domain SPIs require `network.outbound`.  Unknown
capability keys in a service manifest fail validation; legacy inert labels
with `autoreg.`, `captcha.`, `imap.`, or `spi.` prefixes are still accepted
for old manifests but never become host power grants.

This is a broker boundary, not an OS sandbox.  It does not prevent plugin code
from opening its own sockets, reading files, or spawning processes directly;
it only gates powers the host brokers or injects.

### `host_driver` capability (elevated trust class)

`host_driver` is a manifest-declared capability
(`"capabilities": ["host_driver"]`) that grants a service plugin
**elevated trust**, subject to an entitlement check:

- **Entitled-only.** At discovery the host resolves the effective
  entitlements; a plugin that is not entitled to run `host_driver`
  behavior starts as a normal plugin (the flag is simply not granted).
  Desktop / admin (`"*"`) contexts pass automatically.
- **Real user TEMP/TMP.** A `host_driver` plugin's child process sees
  the real user `TEMP`/`TMP` (from the host environment, falling back
  to the OS temp root) instead of the per-sidecar scoped temp dir.
  `USERPROFILE`/`HOME` process-environment scoping is **unchanged for
  every plugin** — the child env never carries the real profile; the
  real home location is instead exposed deliberately and narrowly via
  the `host_env` handshake field below.
- **Normal caps.** The community/sandbox 5s call-timeout cap (and the
  256MB memory cap where it applies) is not applied to a host_driver
  host: it keeps the default 30s timeout and unlimited memory.
- **Community/sandbox stripped.** The capability is only honored for
  `local` (dev) and `cache` (signed) sources. A community or sandbox
  manifest declaring `host_driver` is stripped at discovery — the
  capability is ignored, and the plugin runs with full sandbox caps.
- **Handshake.** The host advertises `host_driver` in the
  `plugin.init` `supported` list, so a plugin can detect host support
  at runtime.
- **`host_env` in `plugin.init`.** A granted `host_driver` plugin
  receives an additional top-level `host_env` field in the
  `plugin.init` params: `{home, temp, path}` — the real user home
  directory, the real user temp directory and the real user `PATH`.
  These are locations, not secrets: the sandbox correctly reduces the
  child `PATH` and scopes `HOME`/`TEMP`, but a host_driver plugin
  orchestrates host tooling (`git`, `npm`, `docker`, …) and needs the
  real locations to look them up. The intended use is resolving tool
  binaries by searching `host_env.path` entries — **not** replacing or
  mutating the process environment. Plain plugins never receive the
  field; code must treat it as optional (`init_params.get("host_env")`)
  because older hosts do not send it.

**Migration note for plugins:** plugins that need the real user temp
directory (e.g. tools that spawn IDEs or CLIs writing to `%TEMP%`)
should add `"host_driver"` to their manifest `capabilities`. Without
it, behavior is unchanged — the child keeps the scoped
`<temp-root>/sidecar-env/<name>/tmp` directory. The capability is
inert on hosts that do not advertise it in `supported`.

### Metrics

`metrics` is a reserved command name: when the dispatcher routes
`plugin.{id}.metrics`, the bridge short-circuits to host-side counters
and never forwards the call over RPC (`bridge.py`, `cmd == "metrics"`).
A plugin that registers its own `metrics` command will never see it
called through the namespaced route.

The host serves per-plugin call statistics as
`plugin.{id}.metrics` (HTTP: `POST /api/plugin.{id}.metrics`):

```json
{
  "calls": 12,
  "errors": 1,
  "avg_latency_ms": 3.4,
  "last_error": "boom",
  "by_command": {
    "health_check": {"calls": 10, "errors": 0},
    "echo": {"calls": 2, "errors": 1}
  }
}
```

| Field | Type | Description |
|-------|------|-------------|
| `calls` | `int` | Total dispatched calls since the plugin started. |
| `errors` | `int` | Calls that returned an error. |
| `avg_latency_ms` | `float` | Average dispatch latency in milliseconds. |
| `last_error` | `str \| null` | Message of the most recent error (`null` when none). |
| `by_command` | `dict` | Per-command breakdown: `{name: {"calls": int, "errors": int}}`. |

### Error handling

Handler exceptions are caught by the server and returned as JSON-RPC
error responses (code `-32603`, internal error) — the server never
crashes. Unknown method names return `-32601` (method not found).

### Timeouts

The host applies a per-call timeout (default 30s). On timeout, the
child process is killed (kill-tree) and `RpcTimeoutError` is raised.
The host restarts the plugin once on crash; a second crash marks it
dead.

### Per-command timeout

A command MAY declare `timeoutSeconds` in its `contributions.commands[]`
entry to override the default per-call timeout for that command; the host
honors the declared value when it routes the call. The declared value
never lifts the community/sandbox cap (5s).

```json
{"name": "stack_start", "readonly": false, "timeoutSeconds": 300}
```

### Async jobs (long operations)

A handler must return within its timeout. A long-running operation MUST
NOT block the handler for its whole duration: return immediately with

```json
{"accepted": true, "actionId": "<id>"}
```

and run the work out-of-band. The host/client then polls a readonly
status command — by convention `action_status` — until the action
reports completion:

```json
{"busy": true, "recent": [
  {"id": "<id>", "cmd": "<command>", "status": "running",
   "startedAt": "2026-01-01T00:00:00Z"}
]}
```

`action_status` is readonly and returns
`{busy, recent: [{id, cmd, status, startedAt, finishedAt?, exit?}]}`.
Poll it until the action reports completion (`finishedAt` present), then
read `exit` / the result. A command that refuses to start — e.g. a
single-flight queue already running another action — returns
`{"accepted": false, "reason": "<why>"}` rather than raising.

The plugin's stdout is a single JSON-RPC channel. A handler that also
prints human output must redirect it locally (e.g.
`contextlib.redirect_stdout`); the server pins its own output stream at
`serve()` start, so responses keep flowing to the host while that
redirect is active.

---

## 3. Using `RpcPluginServer`

The `autoreg.plugin.rpc.RpcPluginServer` class implements the server
side of the protocol. Plugin authors register handlers and call
`serve()`:

```python
from autoreg.plugin.rpc import RpcPluginServer

server = RpcPluginServer()
server.set_init_handler(handle_init)
server.register("health_check", handle_health_check)
server.register("echo", handle_echo)
server.serve()  # blocks until plugin.shutdown
```

`RpcPluginServer` handles `plugin.init`, `plugin.ping`,
`plugin.shutdown`, and `plugin.call` dispatch automatically. Handler
exceptions are caught and returned as JSON-RPC errors.

### Vendored server (standalone operation)

When `autoreg` is not on `sys.path` (standalone plugin without the
host's Python tree), the generated `__main__.py` uses a 3-line
try-import that falls back to a **vendored** copy of
`RpcPluginServer`:

```python
try:
    from autoreg.plugin.rpc import RpcPluginServer
except ImportError:
    from ._vendor.rpc_server import RpcPluginServer
```

The vendored module (`<pkg>/_vendor/rpc_server.py`) is extracted from
the canonical `autoreg/plugin/rpc.py` at scaffold/dev-install/publish
time by `stitch_plugin_tools`. It contains the server-side subset only
(`RpcPluginServer`, exception classes, `_error` helper) — no client-side
code. The vendored file is stdlib-only (json, sys, threading, time,
typing) and importable standalone.

The `dev-install` and `vendor` commands refresh `<pkg>/_vendor/` from
the canonical source (idempotent byte-refresh), so the dev install
always carries the current vendored server. The publish workflow
vendors into the staged copy before signing.

---

## 4. Declarative UI Schema

When `contributions.ui.kind = "declarative"`, the host renders the
plugin's page from a fixed **nodes vocabulary**. No arbitrary JavaScript
or HTML from the plugin enters the frontend.

### Boundary rule

The declarative vocabulary covers **fixed-layout pages**: headings,
sections, fields, tables, buttons, card grids, and rendered markdown.
Pages that need polling/realtime, arbitrary HTML/rich-text (the
`markdown` node renders a safe subset only — no raw HTML passthrough),
drag-and-drop, or virtual scrolling must use `kind = "core_page"` (a
host page that binds to plugin commands). Anything beyond the node
dictionary stays `core_page`.

The vocabulary above is the **frozen v2 contract**: node kinds and their
fields only change by a schema revision (new kinds are additive and the
renderer tolerates unknown kinds). Additive field revisions land without
new kinds — so far: `rowActions` on the table node (row-scoped actions,
see below), and the `card_grid` + `markdown` node kinds (additive
revision — existing manifests render unchanged). Known deferred
extensions (tabbed pages, modals) are v3 candidates — until then, pages
that need them stay `core_page`.

### Schema

```json
{
  "title": "plugin.my-plugin.title",
  "nodes": [
    {"kind": "heading", "text": "plugin.my-plugin.heading", "level": 2},
    {
      "kind": "section",
      "title": "plugin.my-plugin.section",
      "nodes": [
        {
          "kind": "table",
          "id": "items",
          "columns": [
            {"key": "id", "label": "ID"},
            {"key": "title", "label": "plugin.my-plugin.col.title"}
          ],
          "source": {"command": "list_items"}
        }
      ]
    },
    {
      "kind": "field",
      "field": "text",
      "id": "ask-field",
      "label": "plugin.my-plugin.ask",
      "placeholder": "plugin.my-plugin.ask.placeholder"
    },
    {
      "kind": "button",
      "id": "ask-btn",
      "label": "plugin.my-plugin.ask.btn",
      "command": "ask",
      "params": {"text": ""},
      "paramsFrom": {"text": "ask-field"},
      "variant": "primary"
    }
  ]
}
```

### Node kinds

| Kind | Purpose | Key fields |
|------|---------|------------|
| `heading` | Section heading. | `text`, `level?` (1-6). |
| `section` | Group of nodes with an optional title. | `title?`, `nodes: UiNode[]`, `collapsible?: boolean`, `defaultOpen?: boolean`. Collapsible sections use native disclosure and start closed unless `defaultOpen` is true. |
| `field` | Input field. | `field`: `"text"` \| `"select"` \| `"toggle"` \| `"textarea"` \| `"secret"` (v2.3: multiline / masked-with-toggle input), `id`, `label`, `value?`, `options?` (for select), `readonly?`, `rows?` (textarea only, default 5), `placeholder?` (text/select/textarea/secret hint; plain string or i18n key, resolved like `label`), `source?` + `valueKey?` (toggle only, v2.1: readonly switch bound to a fetched boolean - see below). |
| `table` | Data table with optional per-row actions. | `id`, `columns: [{key, label}]`, `source: {command, params?, refreshMs?}`, `rowsKey?`, `rowActions?` (per-row action buttons; see below), `empty?` (v2.1 i18n key shown when the source returns no rows). `source.command` must be a readonly command returning rows. |
| `button` | Action button. | `id`, `label`, `command`, `params?`, `paramsFrom?` (param key → field `id` binding), `variant?`: `"primary"` \| `"secondary"` \| `"ghost"` \| `"danger"`, `confirm?` (v2.1 prompt string; see below), `refreshOnSuccess?` (v2.1 node ids refetched after success). |
| `card_grid` | Responsive grid of cards (additive revision). | `id`, `source: {command, params?, refreshMs?}`, `card: {title, subtitle?, body?, image?, tone?, hint?, action?}`, `empty?` (v2.1). `source.command` must be a readonly command returning an array of row objects (or an object wrapping it under `"rows"`); each row renders one card. `tone` (v2.1, row key first / literal `"ok"`\|`"warn"`\|`"down"` fallback) renders a colored dot + border; `hint` (v2.1) renders a small line under the body, resolved like a label. |
| `markdown` | Readonly rendered markdown (additive revision). | `id`, `source: {command, params?, refreshMs?}`, `textKey?` (default `"text"`), `empty?` (v2.1). `source.command` must be a readonly command returning an object whose `textKey` field holds the markdown string (a bare string response is accepted directly). |

### Labels

Labels are plain **i18n key strings** resolved by the frontend `t()`
(e.g. `"plugin.my-plugin.title"` or bundle keys). They are NOT inline
`{"ru": "...", "en": "..."}` objects — the frontend resolves keys via
the plugin's `contributions.i18n` bundle for the current locale.

### Field state and placeholders

The renderer keeps a **page-level field state map**: every `field` node
(including fields nested inside `section` nodes) contributes its initial
value (`value?`, default `""`) at page load, and all inputs render as
controlled components that write back into this map. `placeholder?` is an
optional hint for text/select fields, resolved like `label` (dotted
string → i18n key via the plugin bundle, otherwise rendered as-is).

A toggle field can also bind to a **fetched value** instead of user
input (v2.1): `source: {command, params?, refreshMs?}` plus `valueKey?`
(default `"value"`) renders a disabled switch reflecting the boolean
under `valueKey` in the `source.command` response.

### Interactive toggle actions (v2.2)

A source toggle MAY declare an `action` to become interactive — the
service-plugin bridge on/off switch:

```json
{
  "kind": "field", "field": "toggle", "id": "bridge", "label": "myplugin.bridge",
  "source": {"command": "bridge_status"},
  "valueKey": "enabled",
  "action": {
    "command": "set_bridge",
    "valueParam": "enabled",
    "confirm": "myplugin.confirm.bridge",
    "refreshOnSuccess": ["services"]
  }
}
```

Flipping the switch invokes `plugin.{id}.{action.command}` with
`{...action.params, [valueParam ?? "enabled"]: nextBool}`. Semantics:

- the flip is **optimistic** — the switch moves immediately and rolls
  back with an error toast on a business error (`{success: false}` /
  `{accepted: false}`) or an exception;
- the **mutation response is authoritative**: when the payload carries
  the new state as a boolean under `valueKey` (falling back to the
  conventional `enabled`/`value` keys) the renderer adopts it directly;
  only when no such key is present does it refetch the source. Source
  responses whose request started before the mutation began never
  overwrite the post-mutation state (the invoke layer caches/dedups
  in-flight requests, so a pre-mutation status fetch can otherwise win
  the race);
- `readonly: true` disables interaction even when `action` is present,
  and a source toggle WITHOUT `action` stays a readonly status switch;
- `confirm` (i18n key or literal, resolved like `label`) prompts before
  invoking; `refreshOnSuccess` lists node ids whose sources refetch
  after a successful flip.

The linter requires `action` only on toggle fields WITH a `source`
binding and `action.command` to be declared in `contributions.commands`.

### Source polling and empty states (v2.1)

`table`, `card_grid` and `markdown` sources accept `refreshMs`: the
renderer refetches the source command on that interval (values below
2000 ms are capped to 2000 ms) and clears the interval on unmount.
Absent means fetch-once/on-demand only. The `empty` field (i18n key or
literal, resolved like `label`) replaces the default em-dash when the
source returns no rows/text.

### Button clicks

Button clicks invoke `plugin.{id}.{command}` via the host's
`safeInvoke`, and the result is always surfaced:

- success → the `pluginUi.actionSucceeded` toast. String fields of the
  success payload (envelope keys `success`/`accepted`/`actionId`/
  `error`/`reason` excluded) additionally render in a copyable result
  dialog — this is how outputs like devbox `issue_tokens` →
  `{chatBlock}` reach the user;
- business error (`{success: false, error}` or `{accepted: false,
  reason}`) → an error toast carrying the `error`/`reason` text
  (falling back to `pluginUi.actionFailed` when absent);
- transport failure → the `pluginUi.actionFailed` toast.

A button with `confirm` (v2.1; i18n key or literal, resolved like
`label`) prompts via `window.confirm` before invoking; declining aborts
without calling the command. `variant: "danger"` page buttons without an
explicit `confirm` prompt via the core `pluginUi.confirmRowAction` key —
the same contract row actions follow. `refreshOnSuccess: [nodeIds]`
(v2.1) refetches the named `table`/`card_grid`/`markdown` nodes after a
successful invocation (unknown ids are ignored).

Buttons bind field values through **`paramsFrom`**, a map of
`param key → field id`:

```json
{
  "kind": "button",
  "id": "ask-btn",
  "command": "ask",
  "params": {"text": ""},
  "paramsFrom": {"text": "ask-field"}
}
```

On click, the final params are `{...params}` with every key listed in
`paramsFrom` overridden by the current value of the referenced field.
Keys not listed in `paramsFrom` keep their static `params` value. A
`paramsFrom` entry that references a field id not present on the page
omits that key from the params (the renderer warns once). Buttons
without `paramsFrom` send their static `params` unchanged.

### Row-scoped table actions

Tables support per-row action buttons through `rowActions` (an additive
revision of the frozen v2 contract — older manifests without it render
unchanged). Each entry renders as a button in an extra trailing actions
column on EVERY row:

```json
{
  "kind": "table",
  "id": "totp-keys",
  "columns": [{"key": "label", "label": "plugin.my-plugin.label"}],
  "source": {"command": "list_keys"},
  "rowActions": [
    {
      "id": "remove-key-row",
      "label": "plugin.my-plugin.removeRow",
      "command": "remove_key",
      "variant": "danger",
      "params": {"reason": "manual"},
      "paramsFromRow": {"id": "id"}
    }
  ]
}
```

`label` resolves like every other label (i18n key or plain string).
**`paramsFromRow`** is the row analogue of the button's `paramsFrom`: a
map of `param key → COLUMN KEY of the row`. On click the final params
are `{...params}` with every `paramsFromRow` entry overridden by the
clicked row's value for that column (rows may carry more keys than the
table displays — e.g. totp rows expose `id` without a visible ID
column). A column key missing from the row omits that param entirely
(the renderer warns once). The command runs through the same
`plugin.{id}.{command}` invoke path as button nodes, and a successful
action refetches the table's `source` command so the mutation is
visible immediately.

`variant: "danger"` prompts a confirm dialog (`window.confirm`,
localized via the core `pluginUi.confirmRowAction` key) before invoking;
declining aborts without calling the command. Destructive actions
(delete/remove) MUST use `variant: "danger"`.

### Card grids

`card_grid` (an additive revision of the frozen v2 contract — older
manifests without it render unchanged) renders a responsive grid
(1 column → 2 on `sm` → 3 on `lg`) with one card per row returned by
`source.command`:

```json
{
  "kind": "card_grid",
  "id": "services",
  "source": {"command": "list_services"},
  "card": {
    "title": "name",
    "subtitle": "region",
    "body": "description",
    "image": "icon_url",
    "action": {
      "label": "plugin.my-plugin.refresh",
      "command": "refresh_service",
      "variant": "secondary",
      "params": {"reason": "manual"},
      "paramsFromRow": {"serviceId": "id"}
    }
  }
}
```

`source.command` is a readonly command returning an array of row
objects (or an object wrapping the array under `"rows"`); `null`
renders the empty state. Each of `card.title` / `subtitle` / `body` /
`image` is resolved per row: the string is FIRST treated as a COLUMN
KEY of the row — if the row has that key, the row's value is rendered;
if the row does NOT have the key, the string renders LITERALLY (so
static text like a shared subtitle works). `image` renders an `<img>`
with the resolved value as `src`; an empty resolved value renders no
image. Rows may carry more keys than the card displays (e.g. an `id`
used only by the action).

The optional `card.action` renders one button on EVERY card with the
exact semantics of table `rowActions`: `label` resolves like every
other label; `paramsFromRow` maps `param key → COLUMN KEY of the row`
and overrides `{...params}` on click (a missing column omits that param
and warns once); the command runs through the same
`plugin.{id}.{command}` invoke path; a successful invocation refetches
the grid's `source` command; `variant: "danger"` prompts the same
confirm dialog before invoking.

### Markdown

`markdown` (an additive revision of the frozen v2 contract) renders
readonly markdown fetched from a plugin command:

```json
{
  "kind": "markdown",
  "id": "readme",
  "source": {"command": "get_readme", "params": {"lang": "en"}},
  "textKey": "text"
}
```

`source.command` is a readonly command returning an object; `textKey`
(default `"text"`) names the field holding the markdown string. A bare
string response is accepted as the markdown text directly; `null`
renders the empty state.

Rendering is a **safe subset** — headings (`#`–`######`), bold, italic,
inline code, fenced code blocks, links, unordered/ordered lists, and
paragraphs. The renderer maps markdown DIRECTLY to React elements: no
`dangerouslySetInnerHTML`, no HTML parsing, so raw HTML in the source
(e.g. `<script>`) renders as inert visible text. Links are restricted
to `http(s)`/`mailto` URLs — any other scheme (notably `javascript:`)
renders its text without a hyperlink. Anything beyond the subset
degrades to plain text; pages that need full rich-text/HTML stay
`core_page`.

### Manifest validation gate

`python -m stitch_plugin_tools` runs a structural gate over
`contributions.ui.page`, `contributions.commands` and `contributions.i18n`
at **dev-install**, at **publish**, and in CI
(`manifest-lint '../plugins-src/*/plugin.json'`). It blocks on:

- a node kind outside the frozen vocabulary, or a `field` type outside
  `text`/`select`/`toggle`/`textarea`/`secret`;
- a command reference (button, `source.command`, `rowActions`,
  `card.action`, toggle `action.command`, job start/status/cancel) that is
  not declared in `contributions.commands`;
- a toggle field `action` on a non-toggle field or without a `source`
  binding, or an empty/non-string `action.valueParam`;
- a referenced label/`empty`/`hint`/`confirm` i18n key that does not
  resolve in BOTH the `ru` and `en` bundles (including column labels, tab
  labels and the page title);
- a `button.paramsFrom` target `field` id that is not declared on the page;
- a declared i18n key in the plugin namespace that no declarative node or
  tab label references (dead key). `core_page` plugins are exempt — their
  React page owns those keys.

`paramsFromRow` targets that are not a declared table column are a
**warning**, never a block: rows may carry extra keys (e.g. totp rows
expose `id` without a visible column). `refreshOnSuccess` node ids (button
or toggle action) that are not declared on the page are likewise a
warning — the renderer ignores unknown ids.

**Honest scope.** The gate is structural and static. It does NOT catch
semantic param inversion (a button wired to the wrong field with the right
shape), runtime data strings returned by commands, commands the plugin
implements but omits from `contributions.commands` (a commands-surface
concern, not a UI one — e.g. the mail plugin's `wait_otp`/`sync`), or
`core_page` i18n keys that no declarative node references.

---

## 5. i18n Bundles

Translation bundles live in `contributions.i18n`:

```json
{
  "i18n": {
    "ru": {"myplugin": {"title": "Мой плагин"}},
    "en": {"myplugin": {"title": "My Plugin"}}
  }
}
```

The frontend `t()` function resolves keys in the form
`plugin.{id}.{key}` by walking the dot-path through the plugin's
nested bundle for the current locale. For example,
`plugin.myplugin.myplugin.title` walks `bundle["myplugin"]["title"]`.
Missing keys return the key string as-is (no crash). Bundles MUST be
nested objects — flat keys (e.g. `"myplugin.title"`) never resolve
because `walkBundle` walks each path segment as a separate object key.

---

## 6. Storage & Migrations

When `contributions.storage.sqlite = true`, the host creates a
per-plugin data directory at `data/plugins/{id}/` and passes
`db_path = data/plugins/{id}/plugin.db` in the `plugin.init`
handshake.

The plugin owns its SQLite database exclusively. The host never reads
or writes it directly — all access is via RPC commands.

### Migration flow

1. Host spawns the plugin and calls `plugin.init` (passes `db_path`).
2. If `contributions.storage.migrations` is not `null`, the host
   calls `plugin.call` with `name = "_migrate_db"` and
   `{from_version, to_version}`.
3. The plugin creates or migrates its tables (raw SQL or Alembic).
4. The host then accepts regular `plugin.call` commands.

The plugin never writes to core SQLite tables. Core never reads
plugin SQLite directly.

---

## 7. Entitlements

Service plugins are gated by the same entitlement system as v1
plugins. Desktop and admin roles get `"*"` (all plugins)
automatically. Other roles require explicit grants via the
`grant_commands` seed or the admin UI.

When a caller is not entitled to a plugin, the bridge returns HTTP
403. Unknown plugins (no host in registry) return 404. RPC timeouts
return 504.

---

## 8. Dev Loop (`plugins-local`)

The dev loop uses `plugins-local/` — a directory of unsigned packages
that the host discovers when `STITCH_DEV_MODE=1`.

The official service plugins live in their own **public repos**
([`StitchWB/stitch-antigravity`](https://github.com/StitchWB/stitch-antigravity), [`stitch-cards`](https://github.com/StitchWB/stitch-cards), `stitch-freemodel` (private),
[`stitch-mail`](https://github.com/StitchWB/stitch-mail), [`stitch-notebooklm`](https://github.com/StitchWB/stitch-notebooklm), [`stitch-opencode`](https://github.com/StitchWB/stitch-opencode), [`stitch-radar`](https://github.com/StitchWB/stitch-radar),
[`stitch-relaycheck`](https://github.com/StitchWB/stitch-relaycheck), [`stitch-sheets`](https://github.com/StitchWB/stitch-sheets), [`stitch-totp`](https://github.com/StitchWB/stitch-totp)) — that is
their source of truth and where external PRs land. The hub mounts them as git
submodules at `plugins-src/` (pinned commit; advance with
`scripts/bump_service_plugins.py`). Each plugin
commits its `_vendor/rpc_server.py`, so a bare clone runs it standalone
(`python -m <module>` from the plugin dir) without `pip install -e`.
`dev-install` and the `vendor` command refresh `_vendor/` from the
canonical `autoreg/plugin/rpc.py` on demand, and discovery warns when a
package's vendored server drifts.

For community-authored plugins see the [community catalog](https://github.com/StitchWB/stitch-plugin-catalog).

### Prerequisites

The `stitch_plugin_tools` package must be importable. Either install it
editable from the repo root (one-time):

```bash
pip install -e python/
```

Or run all `python -m stitch_plugin_tools` commands from the `python/`
directory (where `stitch_plugin_tools/` is a direct subpackage). The
`sign` and `dev-install` commands take a package directory argument, so
you can pass an absolute path regardless of cwd:

```bash
# From repo root (after `pip install -e python/`):
python -m stitch_plugin_tools sign /abs/path/to/my-plugin/ --key /abs/path/to/private.key

# Or from python/ dir (no install needed):
cd python/
python -m stitch_plugin_tools sign /abs/path/to/my-plugin/ --key /abs/path/to/private.key
```

### Quick start

```bash
# 1. Scaffold a new service plugin (from repo root after `pip install -e python/`):
python -m stitch_plugin_tools new my-plugin/ --id my-plugin

# 2. Exercise commands instantly in the local REPL (no host boot):
python -m stitch_plugin_tools run my-plugin/

# 3. Run the plugin's own tests (tests/test_plugin_protocol.py):
python -m stitch_plugin_tools test my-plugin/

# 4. Generate a signing keypair (one-time):
python -m stitch_plugin_tools keygen --out keys/

# 5. Sign the package (optional in dev mode, required for production):
python -m stitch_plugin_tools sign my-plugin/ --key keys/private.key

# 6. Dev-install to plugins-local:
python -m stitch_plugin_tools dev-install my-plugin/

# 7. Start the host with dev mode:
STITCH_DEV_MODE=1 python -m stitch_backend
```

The author loop is: `new` -> edit handlers -> `run` (exercise commands
instantly, watch stderr) -> `test` -> `dev-install` for host-level
checks.  `run` spawns the plugin child with `RpcPluginClient`, streams
child stderr live to the tool's stderr prefixed `[<plugin_id>]`, drives
a line-based REPL on stdin (`<command> [json-params]` -> pretty-printed
result), and stubs reverse-RPC `engine.oauth.*` requests so plugins
that use `server.call_host` fail gracefully instead of hanging.  Built
-ins: `ping`, `init-info` (handshake result + capabilities), `logs`
(last 50 child stderr lines), `help`, `exit`/`quit`/EOF/Ctrl-C.

### Local development loop

Three CLI entry points cover the loop without booting the full app.

**One-shot command run.** `run <pkg> <cmd>` spawns the plugin child, runs
one command, and exits:

```bash
python -m stitch_plugin_tools run my-plugin/ health_check --params @params.json --json
```

`--params` takes an inline JSON object or `@file`. `--json` emits JSONL
events on stdout: `ready` (`{plugin_id, commands, data_dir}`) then `call`
(`{command, ok: true, result}` or `{command, ok: false, error: {code,
message}}`). Exit codes: `0` ok, `1` runtime failure (command error,
timeout, protocol break), `2` bad package (missing/invalid manifest,
unresolvable entry module, bad `--params`). Without a command, `run <pkg>`
opens the interactive REPL (built-ins `ping`, `init-info`, `logs`, `help`,
`exit`).

**Watch mode.** `run <pkg> --watch` (or `run <pkg> <cmd> --watch`) polls
the package source tree by mtime (stdlib only) and rebuilds the child on
change: kill-tree, respawn, re-attach, then re-run the command or re-open
the REPL against the fresh child. `_vendor/`, `__pycache__`, `*.pyc` and
`*.db` are ignored. The per-plugin run data dir is
`<temp>/stitch-run-<id>`; `--fresh` (default) wipes it, `--keep` preserves
it.

**Gate document.** `check <pkg> --json` runs every gate for the plugin
kind and prints a machine-readable document (`schema_version: 1`):

```bash
python -m stitch_plugin_tools check my-plugin/ --json
```

Gates: `ruff`, `manifest-lint` (service), `pytest` (when `<pkg>/tests`
exists), `contract` (static-AST commands<->handlers), `engine`,
`capability`, `typegen-drift`, `vendor-drift`, `classify`. Exit codes: `0`
no blocking gate failed, `1` a blocking gate failed, `2` bad package or
classify could not run. `verify` is a thin alias for `check`
(human-readable output, no `--json`).

**Integration loop.** `dev-backend` runs the real backend headless for
plugin development:

```bash
python -m stitch_plugin_tools dev-backend [--watch] [--data-dir <dir>]
python -m stitch_plugin_tools invoke <plugin-id>.<cmd> --params @params.json --json
```

`dev-backend` scopes every writable path into a dev data dir (default
`<temp>/stitch-dev-backend`, `--data-dir` to override), disables auth,
drops `TOKEN_ENCRYPTION_KEY`, and binds `127.0.0.1:25584` (`--port` to
change). It also redirects `LOCALAPPDATA` into that dir. The point is
isolation: a plugin under
development must not read or write the real secret store (the Fernet key
and the user's live `plugins-local/`), so the dev backend gets a throwaway
SQLite DB and a private plugin dir. The default data dir is stable across
runs, so `dev-install`ed plugins persist; `--data-dir` pins it explicitly.
`--watch` reloads service plugins when their sources change. `invoke`
POSTs a command to the running backend (`--url` defaults to
`http://127.0.0.1:25584`) and prints the JSON body.

**UI preview.** The declarative page renders against the dev backend
through the Vite dev server, which proxies `/api` (and `/v1`) to the
backend port (`vite.config.ts`; `STITCH_API_PORT` or `25584`). The recipe:
`check` the package, run `dev-backend`, `dev-install` the plugin, then
`npm run dev` — the plugin's tab/page renders at the Vite port (5174)
against live backend data.

**Reload contract.** `POST /api/reload_service_plugin` (admin-only, body
`{"plugin_id": "<id>"}`) reloads ONE plugin: it re-reads `plugin.json`
from disk and swaps the host, unlike `restart_service_plugin` which only
restarts the existing process. A reload loses any in-memory session state.
A plugin that must survive a reload persists resumable state under its
`data_dir` (passed in the `plugin.init` handshake).

**External-developer prerequisites.** `check` and `run` need only `ruff`
(plus `pytest` when the package has `tests/`); they operate on the package
directory alone. `httpx` and `cryptography` are imported lazily and are
needed only by the publish / install paths (`publish`, `publish-all`,
`install-from`, `attest`, `catalog-snapshot`, `codes`, `drift`,
`publish-selectors`). The tooling itself is not published as a standalone
package — run it from a Python environment where `stitch_plugin_tools` is
importable (the hub repo's `.venv`).

### Upgrading an authored plugin

When the scaffold conventions change, migrate an existing package with
`upgrade` — it rewrites only the canonical regions (vendored server,
`_generated_by` marker, generated manifest fields, the marked
`stitch-canonical` section of `AGENTS.md`) and never touches
your handlers, storage schema, contributions, or `AGENTS.md` content
outside the markers. A missing `AGENTS.md` is created; a hand-written
one without markers keeps every byte — the canonical section is
appended after the existing content:

```bash
# 1. Preview — writes <package>/upgrade.diff, changes nothing:
python -m stitch_plugin_tools upgrade my-plugin/

# 2. Review the diff, then apply:
python -m stitch_plugin_tools upgrade my-plugin/ --apply
```

The v2→v3 migration replaces the inline `RpcPluginServer` fallback
class with a 3-line try-import + creates `_vendor/rpc_server.py` from
the canonical source. The `dev-install` command also refreshes
`_vendor/` from canonical on each install (idempotent byte-refresh), so
the dev install always carries the current vendored server.

Packages without a `_generated_by` marker, `generated_by` manifest
field, or v2-era inline fallback block predate scaffold v2 and are
reported as legacy (manual migration — see
`docs/plugin-authoring.md` §7).

### Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `STITCH_PLUGINS_DIR` | `<app_data>/stitch-manager` | Base dir for `plugins-local/` and `plugins/` (cache). Override for tests. |
| `STITCH_DEV_MODE` | `0` | When `1`, unsigned packages from `plugins-local/` are allowed. |
| `STITCH_PLUGIN_PUBKEY` | bundled | Base64 ed25519 public key for signature verification. |

### Discovery

On startup, the host scans `plugins-local/` (dev) and `plugins/`
(cache) for `kind=service` manifests. For each:

1. `register_manifest(plugin_id, manifest)` — stores metadata.
2. Creates a `ServicePluginHost` with the manifest's `entry.module`.
3. `register_host(host)` + `await host.start()`.
4. Skips unhealthy hosts with a warning log (never crashes startup).

`plugins-local/` takes precedence over `plugins/` (cache) when both
have the same plugin id.

### Vendor drift detection

On startup, `_start_one` checks each package's `<pkg>/_vendor/rpc_server.py`
against the canonical source text. The vendored file header embeds
`_VENDOR_SOURCE_SHA256` — a SHA-256 computed over the canonical text
**excluding the hash line itself** (avoiding self-reference: the hash
line's value depends on the hash, so including it would create an
unsolvable fixed-point).

When the vendored file drifts (hand-edited, or generated from a
different canonical source), the host logs a **WARNING** naming the
plugin and the fix command (`python -m stitch_plugin_tools vendor
<package>`). The plugin **still starts** — drift is a visibility nudge,
not a block. The `upgrade` tool's vendor region and `dev-install`
refresh exist to fix drift; discovery only warns.

Packages without a `_vendor/` dir also return `False` from
`vendored_matches_canonical()` — the warning fires but startup
proceeds (the plugin may use the `autoreg.plugin.rpc` import path
instead of the vendored fallback).

### `list_service_plugins`

The readonly command `list_service_plugins` returns all discovered
service plugins with their status, version, commands, UI metadata,
and i18n bundles — everything the frontend needs to render dynamic
tabs and pages.  Sandbox plugins are **never** surfaced here (they
are per-user, not global).

---

## 8.1. Developer Sandbox (server)

The **developer sandbox** lets an authenticated plugin author install a
plugin from their own git source into a **per-user sandbox scope** on
the server.  The sandboxed plugin runs on the server inside the user's
private scope, is visible and callable **only by its owner**, and
**shadows** any global plugin with the same id for that owner.

### Storage layout

```
<base>/sandbox/<user_id>/<plugin_id>/          # package dir
<base>/sandbox/<user_id>/<plugin_id>-data/     # data dir (plugin.db)
```

`<base>` is the same root as `plugins-local/` (honors
`STITCH_PLUGINS_DIR`).  The data dir is kept beside the package dir
with a `-data` suffix so uninstalling the package never nukes the data
dir in one `rmtree` (the lifecycle code removes them independently).

### Gates

Sandbox installs are **dev-tier** — they require `STITCH_DEV_MODE=1`
OR the caller's role to be `admin` (OR `trust=True` passed explicitly).
This mirrors `sources._gate_dev` semantics so production servers can
lock the feature down by leaving the flag off and not granting admin.

Community sandbox caps **always** apply to sandbox hosts regardless of
env: 5s call timeout + 256MB memory limit (same as community-origin
hosts — unsigned subprocesses running on the server).

### Install flow (`sandbox_install`)

```json
{
  "url": "https://github.com/author/my-plugin",
  "ref": "main",
  "sha256": null,
  "trust": false,
  "force": false
}
```

1. Require an authenticated caller (`_caller_user_id` present; guests
   → 403).
2. Dev-tier gate (`STITCH_DEV_MODE` OR admin role OR `trust=True`).
3. Fetch via `sources.fetch` (git clone or release download + sha256
   verify — reuses the existing fetch machinery, no duplication).
4. Validate manifest; refuse `engine.min` newer than
   `SERVICE_ENGINE_VERSION`.
5. Apply TOFU pin per `(user_id, plugin_id)` — scoped pins live in a
   separate file (`sandbox_plugin_pins.json`); global pins are
   untouched.  Pin mismatch without `force=True` → refuse.
6. Copy package to `<base>/sandbox/<user_id>/<plugin_id>/`.
7. Register manifest in the sandbox manifest registry.
8. Start or refresh the sandbox host (on-demand — see lifecycle).

Returns `{success, plugin_id, version, pinned_sha}`.

### Lifecycle

Sandbox hosts are **never** started at app boot.  They are started
**on demand** when the owner routes a `plugin.{id}.{cmd}` call to
their sandbox (lazy start via `ensure_sandbox_host`).

A lightweight periodic task (60s tick, started in the app lifespan)
stops hosts idle > 15 minutes (`host.stop()`).  Stopped hosts stay
registered for cheap restart — the next call from the owner
re-starts them via `ensure_sandbox_host`.

`stop_all_sandbox()` is called on app shutdown (pre-sets `_stopping`
on every sandbox host so the crash monitor doesn't race the
supervisor's kill-tree).

### Routing (shadowing)

When a caller routes `plugin.{id}.{cmd}`:

| Caller | Sandbox host exists for `(caller, id)`? | Route |
|--------|------------------------------------------|-------|
| Authenticated owner | Yes | **Sandbox host** (bypasses entitlement gate — it's the owner's dev artifact) |
| Authenticated non-owner | No (lookup is keyed by `caller_user_id`) | Global host (normal entitlement gate) |
| Guest (no session) | No (`caller_user_id` is None) | Global host (normal entitlement gate) |
| Any | No sandbox + no global host | 404 |

The `metrics` host-served special-case works for sandbox hosts too
(served from host counters, no RPC roundtrip).

### Owner commands

| Command | Params | readonly | Description |
|---------|--------|----------|-------------|
| `sandbox_install` | `{url, ref?, sha256?, trust?, force?}` | No | Install from git/release source into the caller's sandbox. |
| `sandbox_list` | `{}` | Yes | List the caller's sandbox plugins: `{id, version, status, pinned_source}`. |
| `sandbox_logs` | `{plugin_id, lines?}` | Yes | Last N lines from the sandbox host's stderr ring buffer. |
| `sandbox_restart` | `{plugin_id}` | No | Stop+start the sandbox host. |
| `sandbox_uninstall` | `{plugin_id}` | No | Stop host + remove package/data dirs + drop registry + remove scoped pin. |

All commands are scoped strictly to `_caller_user_id` — guests get
403, and a user never sees another user's sandbox (404 for unknown /
not-owned ids).

### Security checklist

- **Path safety**: `plugin_id` is validated by the manifest id regex
  (`[A-Za-z0-9][A-Za-z0-9_-]*`) before any path join — no traversal.
- **Data dir isolation**: a sandbox host's `data_dir` is under the
  user's sandbox dir (`<base>/sandbox/<user_id>/<plugin_id>-data`),
  overriding the host's default data dir.
- **No global exposure**: sandbox hosts are never surfaced via
  `list_service_plugins` (global discovery list stays unchanged).
- **TOFU pin**: scoped per `(user_id, plugin_id)`; mismatch refuses
  without `force` (force is owner-implicit since the command is
  scoped to the caller).
- **Sidecar name isolation**: sandbox hosts use
  `sidecar_name = "sandbox:<user_id>:<plugin_id>"` so two users with
  the same plugin id don't collide on the supervisor's
  `plugin:<plugin_id>` namespace.

---

## 9. Publishing

### Server publish (official)

```bash
python -m stitch_plugin_tools publish my-plugin/ \
    --server-url http://localhost:8900 \
    --admin-key <admin-key> \
    --key keys/private.key
```

This signs (if a key is provided), zips the package, computes the
transport sha256, and POSTs to `/admin/publish`. The server stores
the package in its cache and serves it to clients via the sync
endpoint.

> **Tip:** run `upgrade --apply` (§8) before publishing a package
> authored against an older scaffold — it touches the manifest, so
> re-sign afterwards (the `publish` command signs for you when `--key`
> is passed).

### Community catalog (source index)

The community catalog ([`StitchWB/stitch-plugin-catalog`](https://github.com/StitchWB/stitch-plugin-catalog)) is a
**source index**: each entry points at a git repo or a GitHub release
tarball — the catalog no longer hosts zip packages.  Installation
reuses the existing `install_from_source` machinery (git clone or
release download + sha256 verify) with **TOFU pin protection** so a
compromised catalog entry pointing at a different ref or tarball is
surfaced as a visible pin mismatch.

#### Entry shapes

A catalog entry MAY carry a `source` field in addition to the legacy
fields.  Three shapes are accepted:

**Legacy (zip-era, backward compatible):**
```json
{
  "id": "kiro-autoreg",
  "version": "1.0.0",
  "path": "plugins/kiro-autoreg/1.0.0",
  "sha256": "<hex64>"
}
```
Legacy entries install via the old zip-download flow (unchanged).  No
TOFU pin is recorded.

**Git source:**
```json
{
  "id": "my-plugin",
  "version": "2.0.0",
  "source": {
    "type": "git",
    "url": "https://github.com/author/my-plugin",
    "ref": "main"
  }
}
```
`ref` is a branch, tag, or 40-char commit SHA (default: `main`).  The
install clones `url@ref`, pins the resolved commit SHA into a
`.source.json` sidecar, and installs to `plugins-local/{id}/` (dev
tier — requires `STITCH_DEV_MODE=1` or `trust=True`).

**Release source:**
```json
{
  "id": "my-plugin",
  "version": "3.0.0",
  "source": {
    "type": "release",
    "url": "https://github.com/author/my-plugin/releases/download/v3.0.0/pkg.tar.gz",
    "sha256": "<hex64>"
  }
}
```
The install downloads the tarball, verifies `sha256` **before**
extract, and routes by signature: signed → verified cache install;
unsigned → community dir (gated by `STITCH_COMMUNITY_SERVICES` for
`kind=service` or `STITCH_COMMUNITY_ENABLED` for `kind=data`).

Malformed `source` (unknown type, missing `url`, non-hex64 `sha256`)
→ the entry is listed in the catalog but install is refused with a
clear reason.

#### TOFU pinning

After any successful source install, the plugin's pin is recorded in
`<app_data>/plugin_pins.json`:

```json
{
  "my-plugin": {
    "sha": "<commit_sha or release sha256>",
    "url": "<source url>",
    "installed_at": "<iso8601 utc>"
  }
}
```

- **Git mode**: pin = commit SHA from the `.source.json` sidecar.
- **Release mode**: pin = `sha256` from the catalog entry.

On installing a `plugin_id` that already has a pin:

| Prior pin | New pin | `force` | Outcome |
|-----------|---------|---------|---------|
| none | any | — | Proceed + record |
| same sha | same | — | Proceed + re-record |
| different sha | different | `False` | **Refuse** — error names both shas |
| different sha | different | `True` | Proceed + replace pin |

Release-mode pins are checked **before** install (sha256 is known
upfront).  Git-mode pins are checked **after** clone (commit SHA is
only known post-clone); on refusal the new install is rolled back
(removed from `plugins-local/`).

#### `install_community_plugin` command

```json
{
  "id": "my-plugin",
  "version": "2.0.0",
  "force": false,
  "trust": false
}
```

- `force` — TOFU pin override (accept a changed pin).
- `trust` — admin override for the dev-tier gate (git mode only;
  mirrors the `--trust` CLI flag on `install-from`).

Legacy entries (no `source`) ignore `force`/`trust` and use the
existing zip flow.

#### `get_community_catalog` command

Each entry is enriched with `sourceType` (`"git"` / `"release"` /
`"zip-legacy"` / `"malformed"`) and `sourceUrl` for the UI.

### Catalog lint (`catalog-lint`)

The catalog repo's CI calls `catalog-lint` on every PR to catch
malformed entries before merge.  It validates **offline** — never
fetches anything:

```bash
python -m stitch_plugin_tools catalog-lint catalog.json
```

Rules:
1. JSON must parse and be a dict with a `plugins` array.
2. Each entry must have `id` (str) and `version` (semver).
3. `source.type` must be `"git"` or `"release"`.
4. git: `url` required.  release: `url` + `sha256` (hex64) required.
5. Duplicate `id@version` → error.
6. Legacy entries (no `source`) accepted (backward compat).

Exit 0 on success, 1 on any error.  A per-entry report is printed.

### Community submission (`submit_for_review`)

Community plugins are submitted by uploading a signed package to the
server.  The author runs `stitch_plugin_tools publish <pkg>/` (which
signs, zips, and POSTs to `/admin/publish`) or uses the dedicated
submission endpoint:

```bash
# 1. Sign the package (one-time):
python -m stitch_plugin_tools sign my-plugin/ --key keys/private.key

# 2. Submit for review — POST /plugins/submit (requires auth):
curl -X POST https://stitch.example.com/plugins/submit \
     -H "Authorization: Bearer <token>" \
     -F "package=@my-plugin.zip"
```

The server stores the submission in `plugin_submissions` with status
`pending`.  An admin reviews it on the admin UI or via the API:

| Action | Endpoint | Effect |
|--------|----------|--------|
| Approve | `PUT /admin/submissions/{id}/approve` | Materialises the plugin into `plugins/`; visible to installers |
| Reject | `POST /admin/submissions/{id}/reject` | Sets `review_status = rejected` with a reason |
| Delist | `POST /admin/submissions/{id}/delist` | Hides an approved submission without deleting it |

#### Offline attestation

After approval, the reviewer signs an attestation blob on their offline
machine using `stitch_plugin_tools attest`:

```bash
export STITCH_CATALOG_PRIVKEY=<base64 raw 32-byte ed25519 private key>
export STITCH_PUBLISH_URL=https://stitch.example.com
export STITCH_ADMIN_KEY=<admin-key>

python -m stitch_plugin_tools attest \
    --server $STITCH_PUBLISH_URL \
    --submission 42 \
    --reviewer alice
```

The command fetches the approved submission's sha256 from
`GET /admin/submissions/{id}`, signs
`{reviewer}|{reviewed_at}|{sha256}` with the ed25519 key from
`STITCH_CATALOG_PRIVKEY` (base64 raw 32-byte), and uploads the
attestation via `PUT /admin/submissions/{id}/attest`.  The server
verifies it against its configured `STITCH_CATALOG_PUBKEY`.  A verified
attestation gives the plugin the `'verified'` badge in the catalog.

### Signature verification

- `plugins-local/` — unsigned allowed in dev mode (`STITCH_DEV_MODE=1`).
- `plugins/` (cache) — always requires a valid `ed25519:` signature
  against the bundled (or `STITCH_PLUGIN_PUBKEY`) public key.

Unsigned packages from the cache are rejected. The signing key is
offline; the public key ships with the app.

---

## 10. Worked Example: `stitch-notebooklm`

The `stitch-notebooklm` service plugin (source of truth:
[`StitchWB/stitch-notebooklm`](https://github.com/StitchWB/stitch-notebooklm), mirrored to `plugins-src/stitch-notebooklm/`
in this hub) is a complete service plugin that demonstrates the full
contract.

### Layout

```
plugins-src/stitch-notebooklm/          # hub mirror of [`StitchWB/stitch-notebooklm`](https://github.com/StitchWB/stitch-notebooklm)
├── plugin.json                              # v2 manifest (kind=service)
└── stitch_notebooklm/
    ├── __init__.py
    ├── __main__.py                           # RPC entry (JSON-RPC loop)
    ├── service.py                            # NotebookLM API client wrapper
    └── storage.py                            # SQLite (notebooks table)
```

### Manifest highlights

```json
{
  "schema": "stitch.plugin/v2",
  "id": "stitch-notebooklm",
  "kind": "service",
  "entry": {"module": "stitch_notebooklm"},
  "contributions": {
    "commands": [
      {"name": "list_notebooks", "readonly": true},
      {"name": "create_notebook", "readonly": false},
      {"name": "ask", "readonly": false},
      {"name": "generate_audio", "readonly": false}
    ],
    "ui": {
      "kind": "declarative",
      "tabs": [{"id": "notebooklm", "label": "NotebookLM", "icon": "BookOpen", "page": "main"}],
      "page": { /* nodes vocabulary — see §4 */ }
    },
    "i18n": {"ru": {...}, "en": {...}},
    "storage": {"sqlite": true, "migrations": "raw_sql"}
  }
}
```

### Dev loop

```bash
# From the repo root:
python -m stitch_plugin_tools dev-install plugins-src/stitch-notebooklm/
STITCH_DEV_MODE=1 python -m stitch_backend
```

The plugin appears as a tab in the AI Hub. Commands are callable as
`plugin.stitch-notebooklm.list_notebooks`,
`plugin.stitch-notebooklm.create_notebook`, etc.

### E2E test

See `python/tests/test_e2e_notebooklm_plugin.py` for the full
install → start → list → create → list roundtrip → built-in fallback
test.

---

## 11. SDK Reference

### `stitch_plugin_tools` CLI

| Command | Description |
|---------|-------------|
| `new <out_dir> --id <id> [--name …] [--author …] [--version …]` | Scaffold a kind=service plugin package. |
| `wrap <repo_dir> --id <id> [--runtime …] [--out …]` | Wrap an existing local directory as a kind=service plugin package. |
| `upgrade <package_dir> [--apply]` | Migrate an authored plugin to the current scaffold conventions. Previews to `<package>/upgrade.diff`; `--apply` writes. Only canonical regions are rewritten (vendored `_vendor/rpc_server.py`, `_generated_by` marker, generated manifest fields, the marked section of `AGENTS.md`) — author code is never clobbered. A missing `AGENTS.md` is created. Legacy (unmarked) packages get a manual-migration checklist. Handles v2→v3 generation migration (inline fallback → try-import + vendored server). |
| `sync-template [--out <dir>] [--license <file>]` | Regenerate the repo-root `template/` directory (published as the GitHub template repo [StitchWB/stitch-plugin-template](https://github.com/StitchWB/stitch-plugin-template)) from the scaffold internals: scaffolded `stitch-plugin-template` package + vendored server + CI workflow, `.gitignore`, LICENSE, template-grade README, a raw-stdin starter test, `env.example`, and `requirements-dev.txt`. |
| `keygen --out <dir>` | Generate an ed25519 keypair. |
| `sign <package_dir> --key <private.key>` | Sign a plugin package. |
| `check [package_dir] [--json] [--tier fast\|full]` | Run every dev gate for the plugin kind; emit the gate document (`--json`). `--tier fast` (default) runs `tests/unit` or unmarked tests, `full` everything but `tests/e2e`. A package's own ruff config is honoured plus a correctness floor. Exit `0`/`1`/`2`. |
| `verify [package_dir]` | Thin alias for `check` (human-readable output, no `--json`). |
| `verify-signature <package_dir> [--pubkey <public.key>]` | Verify a package signature. |
| `publish <package_dir> [--server-url …] [--key …]` | Sign + zip + POST to server. |
| `publish-all [--only <id>] [--dry-run]` | Publish every official package (services + engine-pack + providers). `--dry-run` packs + validates only. |
| `dev-install <package_dir>` | Copy package to `plugins-local/`. Refreshes `_vendor/rpc_server.py` from canonical on each install. |
| `dev [package_dir] [--keep]` | Inner loop in one command: `doctor`, then the REPL that rebuilds the plugin child on source change. |
| `doctor [package_dir] [--json]` | Show the PATH/TEMP/HOME the plugin gets under the host sandbox and list host tools it invokes by bare name that the reduced PATH will not resolve. Exit `1` when any are found. |
| `dev-backend [--port <n>] [--watch] [--data-dir <dir>]` | Run the real backend headless for plugin development (temp-scoped, throwaway DB, no `TOKEN_ENCRYPTION_KEY`). |
| `invoke <plugin-id>.<cmd> [--params …] [--json] [--url …]` | POST a plugin command to a running dev backend. |
| `run <package_dir>` | Interactive plugin REPL — spawn, stream child stderr live to the tool's stderr prefixed `[<plugin_id>]`, drive commands from stdin (`<command> [json-params]` -> pretty-printed result), and stub reverse-RPC `engine.oauth.*` requests so plugins that use `server.call_host` fail gracefully instead of hanging. Built-ins: `ping`, `init-info`, `logs`, `help`, `exit`. The author loop: `new` -> edit handlers -> `run` -> `test` -> `dev-install`. |
| `test <package_dir>` | Run the plugin's own tests via the venv pytest (`python -m pytest <dir>/tests -q --timeout=60`). No tests dir -> friendly message pointing at the template's `tests/test_plugin_protocol.py`. pytest absent -> error with install hint. |
| `vendor <package_dir>` | Vendor the canonical `RpcPluginServer` into `<pkg>/_vendor/rpc_server.py`. Idempotent — skips the write when the file is already canonical. Run after `dev-install` or before `publish` to refresh the vendored server. |
| `pack-engine <out_dir> [--version …]` | Assemble an engine-pack (captcha solvers). |
| `pack-service <package_dir> <out>` | Assemble a clean, signable copy of a service-plugin package. |
| `pack-provider <provider_id> <out> [--version …]` | Assemble a kind=provider CODE plugin package from a providers tree. |
| `publishable-providers` | Emit the provider publish matrix as JSON. Scans `providers/*/plugin.json`; `distribution.channel == "none"` withholds a provider from publication. |
| `manifest-lint <paths/globs…>` | Validate plugin manifest UI contributions (CI). |
| `validate <package_dir>` | Validate a plugin manifest + cross-check UI contributions. |
| `typegen <package_dir> [--check]` | Generate `_types.py` + `ui-types.d.ts` from command params schemas; `--check` fails on drift. |
| `codes {issue\|list} [--server-url …] [--admin-key …]` | Issue and list activation codes (admin). |
| `install-from <url> [--ref\|--release] [--sha256] [--trust]` | Fetch + install a plugin from a git repo or release tarball. |
| `catalog-lint <catalog.json>` | Validate a community catalog offline (for catalog repo CI). Never fetches anything. |
| `catalog-snapshot <catalog.json> [--id …] [--version …]` | Snapshot third-party catalog sources into the controlled-org store. |
| `attest --submission <id> --reviewer <name> [--server …]` | Offline-sign an approved submission attestation (admin). |
| `classify <path-or-id>` | Publication verdict for a path or plugin id (class/channel/repo). |
| `drift [--server-url …] --plugin <id> [--version …] [--window-hours …] [--package-dir …] [--apply]` | **v1 selector tooling.** Fetch drift report + propose selector weight rerank. Expects `scenario.json` — not applicable to v2 service plugins. |
| `publish-selectors [--server-url …] --plugin-id <id> --plugin-version <ver> --package-dir <dir> [--note …]` | **v1 selector tooling.** Publish a selector overlay pack (hot update). Expects `scenario.json` — not applicable to v2 service plugins. |

### `pack` / `sign` for service plugins

`sign` and `publish` are generic — they walk the entire package
directory and hash every file (no hardcoded file lists). Service
plugin packages (manifest + Python module directory) are handled
identically to engine-packs and provider plugins.

The `zip_package` function in `stitch_plugin_tools.publish` walks the
whole package dir with `os.walk`, so any file layout works — the
manifest lands at the zip root (no wrapping directory), which is what
the client's `extractall` + `install_package` expects.

---

## 12. Sync drivers

In v2, the **frontend** owns the mail sync loop. The `stores/mail.ts`
polling driver (`pollIntervalMs`) calls `email_inbox_*` commands on
each tick. When the `stitch-mail` service plugin is installed and
healthy, the dual-format proxy (`mail_dual.py`) routes those
commands to the plugin subprocess; when the plugin is absent or dead,
the dual router raises a structured HTTP error via
`plugin_runtime/dual_error.py` (`raise_plugin_unavailable` → 400,
`raise_plugin_call_failed` → 504 on timeout / 400 otherwise).  There
is **no built-in fallback** — the caller receives the same error shape
as any command failure (`{"detail": ...}`).

There is **no internal plugin sync loop** in v2 — the plugin process
serves sync ticks only when the frontend polls. This avoids
double-sync (FE polling + internal loop both writing sync state) and
keeps the plugin stateless between ticks.

The host watchdog restarts the plugin once on crash; the next FE poll
tick is served by the restarted plugin.  If the plugin exhausts its
restart-once quota, the dual router raises `raise_plugin_unavailable`
(400) — no silent fallback.

A plugin-internal sync loop (plugin polls its own IMAP on a timer,
independent of the frontend) is **v3 backlog**. When implemented, the
frontend polling would be disabled for that plugin to avoid
double-sync.
