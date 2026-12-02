import { describe, expect, it } from '@jest/globals';
import { containsTokenLikeSecret, isSensitiveKey } from '../../../lib/utils/sensitiveData';

describe('containsTokenLikeSecret', () => {
  it('detects sensitive keys recursively in JSON-like log artifacts', () => {
    expect(
      containsTokenLikeSecret({
        message: 'nested',
        context: { request: { accessToken: 'secret-token-value' } },
      }),
    ).toBe(true);
    expect(containsTokenLikeSecret({ details: { clientSecret: 'secret' } })).toBe(true);
    expect(containsTokenLikeSecret({ details: { api_key: 'key-value' } })).toBe(true);
  });

  it('detects bearer/JWT-shaped strings even without a sensitive object key', () => {
    expect(containsTokenLikeSecret({ message: 'Authorization: Bearer abcdef1234567890' })).toBe(true);
    expect(
      containsTokenLikeSecret({
        message: 'eyJhbGciOiJIUzI1NiIs.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJVadQssw5c',
      }),
    ).toBe(true);
  });

  it('does not classify ordinary ids, messages, or empty redaction metadata as token artifacts', () => {
    expect(containsTokenLikeSecret({ sessionId: 'session-1', correlationId: 'corr-2', message: 'plain' })).toBe(false);
    expect(containsTokenLikeSecret({ token: '' })).toBe(false);
  });

  it('normalizes camelCase and separator variants for key detection', () => {
    expect(isSensitiveKey('accessToken')).toBe(true);
    expect(isSensitiveKey('client-secret')).toBe(true);
    expect(isSensitiveKey('refresh.token')).toBe(true);
  });
});
