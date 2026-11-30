/**
 * permission-gates — structural regression gate for backend permission checks.
 *
 * Bug class: a frontend call site invokes a backend command that is gated
 * server-side (`admin_only=True` on the @register_command/@command decorator,
 * or an `ensure_permission(params, "section.X"/"action.Y")` check inside the
 * command body) WITHOUT any role/permission check on the frontend. The user
 * clicks → guaranteed 403.
 *
 * This test is self-updating — it re-derives the gated-command set from the
 * Python source on every run, so newly gated backend commands automatically
 * extend the gate. No hand-maintained command lists.
 *
 * How it works
 * ------------
 * 1. Backend scan (python/stitch_backend/**.py):
 *    - `@register_command("wire_name", ..., admin_only=True)` and
 *      `@command("wire_name", ..., admin_only=True)` (either decorator, any
 *      formatting — the argument list is extracted with balanced parens, so
 *      multi-line decorators are handled) → gated wire name.
 *    - `ensure_permission(params, "section.X")` inside a command function →
 *      gated wire name (wire name taken from the decorator above the `def`;
 *      falls back to the function name minus the `cmd_` prefix).
 * 2. Wrapper scan (src/lib/backend/**.ts): each `safeInvoke('wire_name')` /
 *      `safeInvokeWithRetry` / `batchInvoke` / `demoInvoke` / `invoke` call
 *      with a gated literal is attributed to the nearest preceding exported
 *      function/const → map wire name → gated TS wrapper name(s).
 * 3. Call-site scan (src/**.{ts,tsx}, excluding __tests__, *.test.*, *.d.ts
 *      and the wrapper layer src/lib/backend/**): a file is flagged when it
 *      - invokes a gated wire name literally (`safeInvoke('gated_wire')`), or
 *      - calls a gated wrapper (`wrapperName(`).
 * 4. A file passes when ANY of these holds:
 *    - it contains a gate token (see GATE_TOKENS below — a real role /
 *      permission check somewhere in the file), or
 *    - the line that references the gated symbol (an `import` line or a
 *      usage line) — or the //-comment block directly above a usage line —
 *      carries an inline escape comment:
 *        // permission-gate: <why the surrounding flow already gates this>
 *      Use this ONLY when gating genuinely lives elsewhere (e.g. the page is
 *      wrapped in <SectionRoute section="…"> / <AdminRoute> in App.tsx, or a
 *      parent component performs the check). Prefer real gates — for
 *      fire-and-forget fetches the cheapest honest fix is
 *      `if (!isAdmin) return;` / `if (!hasPermission('section.x')) return;`.
 *
 * Failure output lists `file:line — symbol — wire — required gate` for every
 * unsuppressed hit so regressions self-explain.
 */

import * as fs from 'fs';
import * as path from 'path';

const REPO_ROOT = path.resolve(__dirname, '../../..');
const PY_BACKEND_DIR = path.join(REPO_ROOT, 'python', 'stitch_backend');
const SRC_DIR = path.join(REPO_ROOT, 'src');
const WRAPPER_LAYER_PREFIX = 'src/lib/backend/';

const GATE_TOKENS = [
  'useEffectiveAdmin',
  'hasPermission(',
  'isAdmin',
  'canManage',
  'can_manage',
  'isOwner',
  'memberReadonly',
  'SectionRoute',
  'AdminRoute',
  'permissions.requiresAdmin',
  'permissions.requiresPermission',
];

const ESCAPE_MARKER = 'permission-gate:';

// ---------------------------------------------------------------------------
// generic helpers
// ---------------------------------------------------------------------------

function walk(dir: string, exts: string[]): string[] {
  const out: string[] = [];
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === 'node_modules' || entry.name.startsWith('.')) continue;
      out.push(...walk(full, exts));
    } else if (exts.some(e => entry.name.endsWith(e))) {
      out.push(full);
    }
  }
  return out;
}

function rel(p: string): string {
  return path.relative(REPO_ROOT, p).split(path.sep).join('/');
}

/** Extract a balanced (...) call starting at the '(' index. */
function extractCall(src: string, parenIdx: number): { args: string; end: number } {
  let depth = 0;
  for (let i = parenIdx; i < src.length; i++) {
    const c = src[i];
    if (c === '(') depth++;
    else if (c === ')') {
      depth--;
      if (depth === 0) return { args: src.slice(parenIdx, i + 1), end: i + 1 };
    }
  }
  return { args: src.slice(parenIdx), end: src.length };
}

// ---------------------------------------------------------------------------
// step 1 — backend gated-command scan
// ---------------------------------------------------------------------------

type GateReason = { kind: 'admin_only' } | { kind: 'permission'; key: string };

const PY_DECORATOR_RE = /@(register_command|command)\s*\(/g;
const PY_WIRE_NAME_RE = /(?:name\s*=\s*)?['"]([a-zA-Z0-9_.:]+)['"]/;
const PY_ADMIN_ONLY_RE = /admin_only\s*=\s*True/;
const PY_DEF_RE = /^[ \t]*(?:async\s+)?def\s+(\w+)/gm;
const PY_ENSURE_RE = /ensure_permission\(\s*params\s*,\s*['"]([^'"]+)['"]/g;

function scanBackendGates(): Map<string, GateReason> {
  const gated = new Map<string, GateReason>();

  for (const file of walk(PY_BACKEND_DIR, ['.py'])) {
    const src = fs.readFileSync(file, 'utf-8');

    // decorator-based gates + decorator → wire-name table
    const decoratorSpans: { start: number; end: number; wire: string | null }[] = [];
    for (const m of src.matchAll(PY_DECORATOR_RE)) {
      const parenIdx = src.indexOf('(', m.index! + m[0].length - 1);
      const { args, end } = extractCall(src, parenIdx);
      const nameM = PY_WIRE_NAME_RE.exec(args);
      const wire = nameM ? nameM[1] : null;
      decoratorSpans.push({ start: m.index!, end, wire });
      if (wire && PY_ADMIN_ONLY_RE.test(args)) {
        gated.set(wire, { kind: 'admin_only' });
      }
    }

    const defs = [...src.matchAll(PY_DEF_RE)];

    for (const m of src.matchAll(PY_ENSURE_RE)) {
      const key = m[1];
      // nearest preceding def = enclosing function
      const def = [...defs].reverse().find(d => d.index! < m.index!);
      if (!def) continue;
      // wire name from the decorator directly above that def
      const dec = [...decoratorSpans].reverse().find(d => d.end <= def.index!);
      let wire = dec?.wire ?? null;
      if (!wire) wire = def[1].replace(/^cmd_/, '');
      if (!gated.has(wire)) gated.set(wire, { kind: 'permission', key });
    }
  }
  return gated;
}

// ---------------------------------------------------------------------------
// step 2 — wrapper scan (src/lib/backend/**)
// ---------------------------------------------------------------------------

/**
 * Yield every `safeInvoke('literal')`-style call in a TS source file. Regex
 * alone can't do this reliably: the optional generic argument may itself
 * contain `;`/`>` (e.g. `safeInvoke<{ selected: string | null }>(`), so the
 * generic is skipped with a tiny balanced-scan instead — `>` only closes the
 * generic when it isn't part of `=>` (arrow types inside the generic).
 */
const TS_CALLEE_RE =
  /\b(?:safeInvoke|safeInvokeWithRetry|batchInvoke|demoInvoke|invoke)\b/g;

function* invokeLiterals(
  src: string,
): Generator<{ name: string; index: number; literalIndex: number }> {
  for (const m of src.matchAll(TS_CALLEE_RE)) {
    let i = m.index! + m[0].length;
    const skipWs = () => {
      while (i < src.length && /\s/.test(src[i])) i++;
    };
    skipWs();
    if (src[i] === '<') {
      let depth = 0;
      while (i < src.length) {
        const c = src[i];
        if (c === '<') depth++;
        else if (c === '>' && src[i - 1] !== '=') {
          depth--;
          if (depth === 0) {
            i++;
            break;
          }
        }
        i++;
      }
      skipWs();
    }
    if (src[i] !== '(') continue;
    i++;
    skipWs();
    const q = src[i];
    if (q !== "'" && q !== '"') continue;
    const litStart = i + 1;
    const end = src.indexOf(q, litStart);
    if (end === -1) continue;
    const name = src.slice(litStart, end);
    if (!/^[a-zA-Z0-9_.:]+$/.test(name)) continue;
    yield { name, index: m.index!, literalIndex: litStart };
  }
}

const TS_EXPORT_RE = /^export\s+(?:async\s+)?(?:function|const|class)\s+(\w+)/gm;
const TS_ANY_FN_RE =
  /^(?:export\s+)?(?:async\s+)?(?:function\s+(\w+)|(?:const|let|var)\s+(\w+)\s*=)/gm;

function scanWrappers(
  gated: Map<string, GateReason>,
): Map<string, { wire: string; reason: GateReason }> {
  // wrapper name -> { wire, reason }
  const wrappers = new Map<string, { wire: string; reason: GateReason }>();

  for (const file of walk(path.join(SRC_DIR, 'lib', 'backend'), ['.ts', '.tsx'])) {
    const src = fs.readFileSync(file, 'utf-8');
    const fns = [...src.matchAll(TS_ANY_FN_RE)];
    for (const inv of invokeLiterals(src)) {
      const reason = gated.get(inv.name);
      if (!reason) continue;
      // nearest preceding function/const definition = containing wrapper
      const fn = [...fns].reverse().find(d => d.index! < inv.index);
      const name = fn ? fn[1] ?? fn[2] : null;
      if (name) wrappers.set(name, { wire: inv.name, reason });
    }
  }
  return wrappers;
}

// ---------------------------------------------------------------------------
// step 3 — call-site scan
// ---------------------------------------------------------------------------

interface Violation {
  file: string;
  line: number;
  symbol: string;
  wire: string;
  reason: string;
}

function scanCallSites(
  gated: Map<string, GateReason>,
  wrappers: Map<string, { wire: string; reason: GateReason }>,
): Violation[] {
  const violations: Violation[] = [];

  const files = walk(SRC_DIR, ['.ts', '.tsx']).filter(f => {
    const r = rel(f);
    if (r.startsWith(WRAPPER_LAYER_PREFIX)) return false;
    if (r.includes('/__tests__/') || r.includes('__tests__')) return false;
    if (r.endsWith('.d.ts') || r.includes('.test.')) return false;
    return true;
  });

  for (const file of files) {
    const r = rel(file);
    const src = fs.readFileSync(file, 'utf-8');
    const lines = src.split('\n');

    // symbol (wrapper name or wire literal) -> first-seen info + suppressed flag
    const hits = new Map<
      string,
      { wire: string; reason: GateReason; lines: number[]; escaped: boolean }
    >();

    // char-offset -> 0-based line index (for multi-line invoke calls the wire
    // literal can sit on a later line than the `safeInvoke` token)
    const lineStartOffsets: number[] = [0];
    for (let i = 0; i < src.length; i++) {
      if (src[i] === '\n') lineStartOffsets.push(i + 1);
    }
    const lineOf = (offset: number): number => {
      let lo = 0;
      let hi = lineStartOffsets.length - 1;
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (lineStartOffsets[mid] <= offset) lo = mid;
        else hi = mid - 1;
      }
      return lo;
    };

    // Multi-line import statements: a `permission-gate:` marker anywhere in
    // the statement escapes every gated symbol the statement names.
    const importLineIdx = new Set<number>();
    let inImport = false;
    let importStart = -1;
    const importBlocks: [number, number][] = [];
    lines.forEach((line, idx) => {
      if (!inImport && /^\s*import\b/.test(line)) {
        inImport = true;
        importStart = idx;
      }
      if (inImport) {
        importLineIdx.add(idx);
        if (/\bfrom\b/.test(line) || /;\s*$/.test(line)) {
          importBlocks.push([importStart, idx]);
          inImport = false;
        }
      }
    });

    const record = (
      symbol: string,
      wire: string,
      reason: GateReason,
      lineIdx: number,
      forceEscaped = false,
    ) => {
      const line = lines[lineIdx];
      const isRef = line.includes(symbol) || importLineIdx.has(lineIdx);
      // Escape: marker on the usage/import line itself, or anywhere in the
      // contiguous //-comment block directly above the usage line.
      let escaped =
        forceEscaped || (line.includes(ESCAPE_MARKER) && isRef);
      for (let k = lineIdx - 1; !escaped && k >= 0; k--) {
        const above = lines[k];
        if (above.includes(ESCAPE_MARKER)) escaped = true;
        if (!/^\s*(\/\/|\/\*|\*)/.test(above)) break;
      }
      const prev = hits.get(symbol);
      if (prev) {
        if (!prev.lines.includes(lineIdx + 1)) prev.lines.push(lineIdx + 1);
        prev.escaped = prev.escaped || escaped;
      } else {
        hits.set(symbol, { wire, reason, lines: [lineIdx + 1], escaped });
      }
    };

    for (const [start, end] of importBlocks) {
      const block = lines.slice(start, end + 1).join('\n');
      if (!block.includes(ESCAPE_MARKER)) continue;
      for (const [name, info] of wrappers) {
        if (block.includes(name)) record(name, info.wire, info.reason, start, true);
      }
      for (const [wire, reason] of gated) {
        if (block.includes(wire)) record(wire, wire, reason, start, true);
      }
    }

    // direct literal invocation of a gated wire name (whole-source scan so
    // multi-line calls like `safeInvoke<T>(\n  'gated_wire'\n)` are caught;
    // report on the line where the invoke expression starts)
    for (const inv of invokeLiterals(src)) {
      const reason = gated.get(inv.name);
      if (!reason) continue;
      const invokeLine = lineOf(inv.index);
      const literalLine = lineOf(inv.literalIndex);
      record(inv.name, inv.name, reason, invokeLine);
      if (literalLine !== invokeLine) record(inv.name, inv.name, reason, literalLine);
    }

    lines.forEach((line, idx) => {
      // call of a gated wrapper symbol
      for (const [name, info] of wrappers) {
        if (new RegExp(`\\b${name}\\s*\\(`).test(line)) {
          record(name, info.wire, info.reason, idx);
        }
      }
    });

    if (hits.size === 0) continue;
    const hasGateToken = GATE_TOKENS.some(tok => src.includes(tok));
    if (hasGateToken) continue;

    for (const [symbol, info] of hits) {
      if (info.escaped) continue;
      const reasonText =
        info.reason.kind === 'admin_only'
          ? 'admin_only'
          : `ensure_permission("${info.reason.key}")`;
      violations.push({
        file: r,
        line: info.lines[0],
        symbol,
        wire: info.wire,
        reason: reasonText,
      });
    }
  }

  return violations.sort((a, b) => a.file.localeCompare(b.file) || a.line - b.line);
}

// ---------------------------------------------------------------------------
// the gate
// ---------------------------------------------------------------------------

describe('permission-gates: frontend callers of gated backend commands', () => {
  const gated = scanBackendGates();
  const wrappers = scanWrappers(gated);

  it('discovers gated backend commands (sanity — non-empty)', () => {
    expect(gated.size).toBeGreaterThan(0);
  });

  it('every call site of an admin_only / ensure_permission command is gated', () => {
    const violations = scanCallSites(gated, wrappers);
    if (violations.length > 0) {
      const report = violations
        .map(
          v =>
            `${v.file}:${v.line} — ${v.symbol} — wire "${v.wire}" — gated by ${v.reason}`,
        )
        .join('\n');
      throw new Error(
        `${violations.length} ungated call site(s) of permission-gated backend commands.\n` +
          `Add a role/permission check (useEffectiveAdmin, hasPermission('section.x'|'action.y'), …), ` +
          `or a '// permission-gate: <reason>' comment on the import/usage line when the gate ` +
          `genuinely lives in a parent (e.g. SectionRoute/AdminRoute in App.tsx).\n\n${report}`,
      );
    }
  });
});
