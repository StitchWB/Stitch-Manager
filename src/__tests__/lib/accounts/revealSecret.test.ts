/**
 * Tests for the lazy account-secret reveal helpers.
 *
 * Locks down:
 *   - presence flags prefer the non-secret `has*` flags but fall back to
 *     inline secret values (legacy/demo rows);
 *   - fetchAccountSecret lazy-invokes the privileged reveal command only
 *     when the row carries no inline value, and never throws into copy UX.
 */

import { describe, it, expect, jest, beforeEach, afterEach } from '@jest/globals';
import {
  accountHasRegistrationPassword,
  accountHasRefreshToken,
  accountHasToken,
  fetchAccountSecret,
} from '../../../lib/accounts/revealSecret';
import type { Account } from '../../../types/generated';

const originalFetch = globalThis.fetch;

const makeAccount = (overrides: Partial<Account>): Account =>
  ({
    id: 42,
    provider: 'kiro',
    email: 'a@b.c',
    token: null,
    refreshToken: null,
    registrationPassword: null,
    ...overrides,
  }) as unknown as Account;

const mockFetchOk = (data: unknown) => {
  globalThis.fetch = jest.fn<any>().mockResolvedValue({
    ok: true,
    status: 200,
    json: () => Promise.resolve(data),
  }) as unknown as typeof fetch;
};

describe('account presence flags', () => {
  it('prefers non-secret has* flags on secretless rows', () => {
    const row = makeAccount({ hasToken: true, hasRegistrationPassword: true, hasRefreshToken: false });
    expect(accountHasToken(row)).toBe(true);
    expect(accountHasRegistrationPassword(row)).toBe(true);
    expect(accountHasRefreshToken(row)).toBe(false);
  });

  it('honors explicit false flags even when inline values exist', () => {
    const row = makeAccount({ token: 'tok', hasToken: false });
    expect(accountHasToken(row)).toBe(false);
  });

  it('falls back to inline secret values for legacy/demo rows', () => {
    const row = makeAccount({ token: 'tok', registrationPassword: 'pw', refreshToken: 'rt' });
    expect(accountHasToken(row)).toBe(true);
    expect(accountHasRegistrationPassword(row)).toBe(true);
    expect(accountHasRefreshToken(row)).toBe(true);
  });

  it('reports absence on rows with neither flags nor values', () => {
    const row = makeAccount({});
    expect(accountHasToken(row)).toBe(false);
    expect(accountHasRegistrationPassword(row)).toBe(false);
    expect(accountHasRefreshToken(row)).toBe(false);
  });
});

describe('fetchAccountSecret', () => {
  beforeEach(() => jest.clearAllMocks());
  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('returns inline values without hitting the backend', async () => {
    const row = makeAccount({ token: 'inline-tok' });
    const value = await fetchAccountSecret(row, 'token');
    expect(value).toBe('inline-tok');
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('lazy-invokes reveal_account_secrets for secretless rows', async () => {
    mockFetchOk({ accountId: '42', token: 'revealed-tok' });
    const row = makeAccount({ hasToken: true });
    const value = await fetchAccountSecret(row, 'token');
    expect(value).toBe('revealed-tok');
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/reveal_account_secrets',
      expect.objectContaining({
        body: JSON.stringify({ accountId: 42, fields: ['token'] }),
      }),
    );
  });

  it('returns null when the revealed secret is absent', async () => {
    mockFetchOk({ accountId: '42', registrationPassword: null });
    const row = makeAccount({ hasRegistrationPassword: true });
    await expect(fetchAccountSecret(row, 'registrationPassword')).resolves.toBeNull();
  });

  it('returns null instead of throwing when the reveal fails', async () => {
    globalThis.fetch = jest.fn<any>().mockRejectedValue(new Error('denied')) as unknown as typeof fetch;
    const row = makeAccount({ hasToken: true });
    await expect(fetchAccountSecret(row, 'token')).resolves.toBeNull();
  });
});
