import {
  formatParamsReviewValue,
  parseSecurityGuardParamsReview,
} from '@/lib/securityGuard/paramsReview';

describe('security guard paramsReview parsing', () => {
  it('parses the backend JSON string once without double-stringifying it', () => {
    const raw = JSON.stringify({
      provider: 'kiro',
      token: '[REDACTED]',
      nested: { count: 2 },
    });

    const parsed = parseSecurityGuardParamsReview(raw);

    expect(parsed.parseFailed).toBe(false);
    expect(parsed.raw).toBe(raw);
    expect(parsed.value).toEqual({
      provider: 'kiro',
      token: '[REDACTED]',
      nested: { count: 2 },
    });
    expect(typeof parsed.value).toBe('object');
  });

  it('preserves malformed backend text and marks it for careful review', () => {
    const parsed = parseSecurityGuardParamsReview('{"provider":');

    expect(parsed.parseFailed).toBe(true);
    expect(parsed.raw).toBe('{"provider":');
    expect(parsed.value).toBe('{"provider":');
  });

  it('formats nested values as readable JSON rather than [object Object]', () => {
    expect(formatParamsReviewValue({ a: 1 })).toBe('{\n  "a": 1\n}');
    expect(formatParamsReviewValue(false)).toBe('false');
    expect(formatParamsReviewValue(null)).toBe('—');
  });
});
