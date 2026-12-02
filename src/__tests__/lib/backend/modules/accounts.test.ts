/**
 * Contract tests for lib/backend/modules/accounts.ts — refreshAccounts wrapper.
 *
 * Locks down the frontend→backend invoke command name + arg shape for the
 * batch refresh command. Mocks global.fetch (HTTP backend via safeInvoke).
 */

import { describe, it, expect, jest, beforeEach, afterEach } from '@jest/globals';
import {
  bulkExportAccounts,
  getAccounts,
  listAccounts,
  refreshAccounts,
  revealAccountSecrets,
} from '../../../../lib/backend/modules/accounts';
import { _resetForTests } from '../../../../lib/backend/core/invoke';

const originalFetch = globalThis.fetch;

const mockFetchOk = (data: unknown) => {
  globalThis.fetch = jest.fn<any>().mockResolvedValue({
    ok: true,
    status: 200,
    json: () => Promise.resolve(data),
  }) as unknown as typeof fetch;
};

describe('lib/backend/modules/accounts — refreshAccounts', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    _resetForTests();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('invokes refresh_accounts with { accountIds }', async () => {
    const result = {
      total: 2,
      updated: 2,
      failed: 0,
      results: [
        { accountId: '1', ok: true, account: { id: 1, email: 'a@b.c' } },
        { accountId: '2', ok: true, account: { id: 2, email: 'd@e.f' } },
      ],
    };
    mockFetchOk(result);

    await expect(refreshAccounts({ accountIds: [1, 2] })).resolves.toEqual(result);
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/refresh_accounts',
      expect.objectContaining({
        body: JSON.stringify({ accountIds: [1, 2] }),
      }),
    );
  });

  it('passes through failures in results', async () => {
    const result = {
      total: 2,
      updated: 1,
      failed: 1,
      results: [
        { accountId: '3', ok: true, account: { id: 3, email: 'a@b.c' } },
        { accountId: '4', ok: false, error: 'timeout' },
      ],
    };
    mockFetchOk(result);

    const res = await refreshAccounts({ accountIds: [3, 4] });
    expect(res.failed).toBe(1);
    expect(res.results[1].ok).toBe(false);
    expect(res.results[1].error).toBe('timeout');
    expect(res.results[1].account).toBeUndefined();
  });

  it('keeps account list/get/export calls out of the invoke response cache', async () => {
    mockFetchOk([]);
    await listAccounts();
    await listAccounts();
    expect(globalThis.fetch).toHaveBeenCalledTimes(2);
  });

  it('list/get are secretless: they never request includeSecrets', async () => {
    // Ordinary account listings must not carry credential material.  Copy and
    // reveal UX goes through the explicit reveal_account_secrets command at
    // click time; secrets only appear when a caller explicitly exports.
    mockFetchOk([]);
    await listAccounts();
    expect(globalThis.fetch).toHaveBeenLastCalledWith(
      '/api/list_accounts',
      expect.objectContaining({
        body: JSON.stringify({ provider: undefined }),
      }),
    );
    const listBody = JSON.parse(
      (globalThis.fetch as jest.Mock<any>).mock.calls.at(-1)![1].body as string,
    ) as Record<string, unknown>;
    expect(listBody).not.toHaveProperty('includeSecrets');

    jest.clearAllMocks();
    mockFetchOk([]);
    await getAccounts({ showArchived: false });
    const getBody = JSON.parse(
      (globalThis.fetch as jest.Mock<any>).mock.calls.at(-1)![1].body as string,
    ) as Record<string, unknown>;
    expect(getBody).not.toHaveProperty('includeSecrets');

    jest.clearAllMocks();
    mockFetchOk('[]');
    await bulkExportAccounts({ accountIds: [1], format: 'json' });
    await bulkExportAccounts({ accountIds: [1], format: 'json' });
    expect(globalThis.fetch).toHaveBeenCalledTimes(2);
  });
});

describe('lib/backend/modules/accounts — revealAccountSecrets', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    _resetForTests();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('invokes reveal_account_secrets with accountId + fields, uncached', async () => {
    const revealed = {
      accountId: '7',
      token: 'tok-secret',
      registrationPassword: 'pw-secret',
      revealedAt: '2026-01-01T00:00:00+00:00',
    };
    mockFetchOk(revealed);

    await expect(
      revealAccountSecrets({ accountId: 7, fields: ['token', 'registrationPassword'] }),
    ).resolves.toEqual(revealed);
    expect(globalThis.fetch).toHaveBeenLastCalledWith(
      '/api/reveal_account_secrets',
      expect.objectContaining({
        body: JSON.stringify({ accountId: 7, fields: ['token', 'registrationPassword'] }),
      }),
    );

    // Secret-bearing: a second identical call must hit the backend again.
    jest.clearAllMocks();
    mockFetchOk(revealed);
    await revealAccountSecrets({ accountId: 7, fields: ['token', 'registrationPassword'] });
    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
  });
});
