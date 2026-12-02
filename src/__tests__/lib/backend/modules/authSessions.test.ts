/**
 * Contract tests for the session-lifecycle auth endpoints: refresh/rotation,
 * inventory, individual revocation, and revoke-all-except-current.
 */

import { describe, it, expect, jest, beforeEach, afterEach } from '@jest/globals';
import {
  listSessions,
  listUserSessions,
  refreshAuthSession,
  revokeOtherSessions,
  revokeSession,
} from '../../../../lib/backend/modules/auth';

const originalFetch = globalThis.fetch;

function mockFetchOk(data: unknown) {
  globalThis.fetch = jest.fn<any>().mockResolvedValue({
    ok: true,
    status: 200,
    text: () => Promise.resolve(JSON.stringify(data)),
  }) as unknown as typeof fetch;
}

function lastFetchCall(): [string, RequestInit?] {
  const calls = (globalThis.fetch as jest.Mock).mock.calls;
  return calls[calls.length - 1] as [string, RequestInit?];
}

describe('auth session lifecycle API wrappers', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('refreshAuthSession posts to /api/auth/refresh with cookies', async () => {
    mockFetchOk({
      success: true,
      session_id: 7,
      expires_at: '2026-01-02T00:00:00Z',
      absolute_expires_at: '2026-01-30T00:00:00Z',
      rotated: true,
      session_token: null,
    });

    await expect(refreshAuthSession()).resolves.toMatchObject({
      success: true,
      session_id: 7,
      rotated: true,
      session_token: null,
    });
    expect(lastFetchCall()).toEqual([
      '/api/auth/refresh',
      expect.objectContaining({ method: 'POST', credentials: 'include' }),
    ]);
  });

  it('listSessions reads the ownership-scoped inventory endpoint', async () => {
    mockFetchOk([
      {
        id: 2,
        user_id: 1,
        created_at: '2026-01-01T00:00:00Z',
        expires_at: '2026-01-08T00:00:00Z',
        absolute_expires_at: '2026-01-31T00:00:00Z',
        last_seen_at: '2026-01-01T01:00:00Z',
        user_agent: 'Agent',
        ip_address: '127.0.0.1',
        current: true,
      },
    ]);

    await expect(listSessions()).resolves.toHaveLength(1);
    expect(lastFetchCall()).toEqual([
      '/api/auth/sessions',
      expect.objectContaining({ method: 'GET', credentials: 'include' }),
    ]);
  });

  it('revokeSession and revokeOtherSessions use the revocation endpoints', async () => {
    mockFetchOk({ success: true, current: false });
    await expect(revokeSession(23)).resolves.toEqual({ current: false });
    expect(lastFetchCall()).toEqual([
      '/api/auth/sessions/23',
      expect.objectContaining({ method: 'DELETE', credentials: 'include' }),
    ]);

    mockFetchOk({ success: true, revoked: 3 });
    await expect(revokeOtherSessions()).resolves.toBe(3);
    expect(lastFetchCall()).toEqual([
      '/api/auth/sessions/revoke_others',
      expect.objectContaining({ method: 'POST', credentials: 'include' }),
    ]);
  });

  it('listUserSessions uses the admin per-user inventory endpoint', async () => {
    mockFetchOk([]);
    await expect(listUserSessions(42)).resolves.toEqual([]);
    expect(lastFetchCall()).toEqual([
      '/api/auth/users/42/sessions',
      expect.objectContaining({ method: 'GET', credentials: 'include' }),
    ]);
  });
});
