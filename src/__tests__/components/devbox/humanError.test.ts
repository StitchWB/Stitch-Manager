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
