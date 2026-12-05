import { describe, it, expect } from '@jest/globals';
import { humanizeDevboxError } from '@/components/devbox/humanError';

describe('humanizeDevboxError', () => {
  it('survives undefined and null instead of crashing the whole UI', () => {
    expect(() => humanizeDevboxError(undefined)).not.toThrow();
    expect(() => humanizeDevboxError(null)).not.toThrow();
    expect(typeof humanizeDevboxError(undefined)).toBe('string');
  });

  it('maps tunnel-warming codes to the human copy', () => {
    expect(humanizeDevboxError('HTTP 502')).not.toBe('HTTP 502');
  });
});

import { formatMcpPermissions } from '@/components/devbox/DevboxProjects';

describe('formatMcpPermissions', () => {
  it('renders the real opencode JSON shape as compact marks', () => {
    const raw = '{"write":"allow","edit":"allow","bash":"allow","webfetch":"deny"}';
    expect(formatMcpPermissions(raw)).toBe('write ✓ · edit ✓ · bash ✓ · webfetch ✗');
  });

  it('summarizes nested glob rules by the star verdict', () => {
    const raw = '{"write":{"*":"allow","/secret":"deny"},"read":"allow"}';
    expect(formatMcpPermissions(raw)).toBe('write ✓ · read ✓');
  });

  it('keeps the legacy paren format working', () => {
    expect(formatMcpPermissions('("write","allow","bash","ask")')).toBe('write ✓ · bash ?');
  });

  it('falls back to raw for unparseable values', () => {
    expect(formatMcpPermissions('zzz')).toBe('zzz');
  });
});
