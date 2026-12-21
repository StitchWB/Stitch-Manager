/**
 * honest-status — structural regression gate for status derived from log scraping.
 *
 * Bug class: run/step/success state computed by scanning user-visible log
 * message text with `.includes(...)`. Log text is a rendering artifact, not a
 * state channel — payloads coincidentally containing keywords ('token',
 * 'email', 'registration complete') produce lying UI: all-green timelines for
 * failed runs, premature step jumps, false success states.
 *
 * Real incident this gates: the AutoReg console timeline jumped to all-green
 * `done` for a run that failed at init, because the summary line
 * "Registration complete: ✓ 0 created, ✗ 1 failed" matched
 * `includes('registration complete')` and the debug result blob's payload keys
 * matched step keywords.
 *
 * The rule
 * --------
 * Inside `src/components/**` and `src/pages/**`, a line that keyword-scans a
 * log/message string (`.includes(`) must not feed a status-ish binding or
 * return — identifiers named step/status/success/done/failed/progress/
 * completed/state (case-insensitive), or a bare `return` inside the scanning
 * function.
 *
 * Legitimate uses escape in exactly two ways:
 * 1. File-level allowlist below — reserved for the ONE documented heuristic
 *    fallback (MissionControlHUD log-parsing, used only when no structured
 *    backend events exist) and pure log-renderers that interpret message
 *    content for display, not for run state.
 * 2. Inline escape comment on the line or directly above it:
 *      // honest-status: <why this scan cannot misrepresent run state>
 *
 * If you are writing status derivation: use structured backend events
 * (registration.progress step vocabulary, pipeline step events, obs:event
 * level field). If none exist for your path, the correct move is to add them
 * backend-side — not to grep harder.
 */

import * as fs from 'fs';
import * as path from 'path';

const SRC_ROOT = path.resolve(__dirname, '../..');

/** Files with a documented, reviewed reason to scan message text. */
const ALLOWLIST = new Set([
  // The heuristic fallback itself — consumed ONLY when no structured
  // progress events exist; outcome-aware and artifact-immune since the
  // failure-honesty rework.
  'src/components/ui/MissionControlHUD.tsx',
  // Log renderers: they shape how a log line is displayed, never run state.
  'src/components/ui/CompactLogFeed.tsx',
]);

const SCAN_ROOTS = ['src/components', 'src/pages'];
const SKIP_DIRS = new Set(['__tests__', 'node_modules']);
const SKIP_SUFFIXES = ['.test.ts', '.test.tsx', '.spec.ts', '.d.ts'];

const STATUS_TOKEN = /\b(step|status|success|succeeded|done|failed|progress|completed|isComplete|isDone|isSuccess|currentStep)\b/i;
const SCAN_LINE = /\.includes\(\s*['"`]/;
const ESCAPE = /honest-status:/;

function* walk(dir: string): Generator<string> {
  if (!fs.existsSync(dir)) return;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (SKIP_DIRS.has(entry.name)) continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      yield* walk(full);
    } else if (/\.(ts|tsx)$/.test(entry.name) && !SKIP_SUFFIXES.some(sfx => entry.name.endsWith(sfx))) {
      yield full;
    }
  }
}

interface Violation {
  file: string;
  line: number;
  text: string;
}

function scanFile(absPath: string): Violation[] {
  const rel = path.relative(path.resolve(SRC_ROOT, '..'), absPath).split(path.sep).join('/');
  if (ALLOWLIST.has(rel)) return [];

  const lines = fs.readFileSync(absPath, 'utf-8').split('\n');
  const violations: Violation[] = [];

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!SCAN_LINE.test(line)) continue;

    // The scanning line must reference message/log-ish text — `.includes` on
    // arbitrary arrays/strings is fine.
    const scansMessageText = /(msg|message|log|line|text|entry)\b/i.test(line) || /\.message\b/.test(line);
    if (!scansMessageText) continue;

    // Does the result feed status-ish state? Look at the same line and the
    // two surrounding lines for status tokens in an assignment/return context.
    const window = lines.slice(Math.max(0, i - 2), i + 3).join('\n');
    const feedsStatus =
      STATUS_TOKEN.test(window) &&
      /(return|=>|=|:)\s*$/.test(lines[i].trimEnd()) === false; // assignment may wrap; window token match is the signal
    if (!feedsStatus) continue;

    // Escape comments: on the line or in the comment block above it. The
    // window is generous (8 lines) because justifications are multi-line;
    // an escape never reaches further than that.
    const above = lines.slice(Math.max(0, i - 8), i + 1).join('\n');
    if (ESCAPE.test(above)) continue;

    violations.push({ file: rel, line: i + 1, text: line.trim() });
  }

  return violations;
}

describe('architecture: honest-status — no run state derived from log scraping', () => {
  it('no status derivation by message keyword scanning outside the allowlist', () => {
    const violations: Violation[] = [];
    for (const root of SCAN_ROOTS) {
      const abs = path.resolve(SRC_ROOT, '..', root);
      for (const file of walk(abs)) {
        violations.push(...scanFile(file));
      }
    }

    if (violations.length > 0) {
      const report = violations
        .map(v => `  ${v.file}:${v.line} — ${v.text}`)
        .join('\n');
      throw new Error(
        `honest-status violations (${violations.length}):\n${report}\n\n` +
          'Run/step/success state must come from structured backend events, not log text. ' +
          'See the header of this test for escape hatches and the doctrine.'
      );
    }
  });
});
