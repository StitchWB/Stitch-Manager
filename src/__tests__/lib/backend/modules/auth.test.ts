/**
 * Session-expiry contract for direct-fetch auth wrappers.
 */

import { describe, it, expect, jest, beforeEach, afterEach } from '@jest/globals';
import {
  createUser,
  getCurrentUser,
  getPermissionsMatrix,
  loginUser,
  setPermission,
  setupUser,
} from '../../../../lib/backend/modules/auth';
import { notifyAuthExpired } from '../../../../lib/backend/core/invoke';

jest.mock('../../../../lib/backend/core/invoke', () => ({
  notifyAuthExpired: jest.fn(),
}));

const originalFetch = globalThis.fetch;
const notifyMock = notifyAuthExpired as jest.Mock;

function mockResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: () => Promise.resolve(body == null ? '' : JSON.stringify(body)),
  } as Response;
}

function mockFetchResolving(response: Response): void {
  globalThis.fetch = jest.fn<any>().mockResolvedValue(response) as unknown as typeof fetch;
}

describe('auth module — expired session propagation', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('GET /api/auth/me 401 returns null and triggers the registered session-expired path', async () => {
    mockFetchResolving(mockResponse(401, { detail: 'Not authenticated' }));

    await expect(getCurrentUser()).resolves.toBeNull();
    expect(notifyMock).toHaveBeenCalledTimes(1);
  });

  it('GET /api/auth/me network failure remains a silent null without session-expired logout', async () => {
    globalThis.fetch = jest.fn<any>().mockRejectedValue(new TypeError('Failed to fetch')) as unknown as typeof fetch;

    await expect(getCurrentUser()).resolves.toBeNull();
    expect(notifyMock).not.toHaveBeenCalled();
  });

  it('auth-admin permissions matrix 401 triggers session expiry before throwing', async () => {
    mockFetchResolving(mockResponse(401, { detail: 'Not authenticated' }));

    await expect(getPermissionsMatrix()).rejects.toMatchObject({ status: 401 });
    expect(notifyMock).toHaveBeenCalledTimes(1);
  });

  it('auth-admin permission mutation 401 triggers session expiry before throwing', async () => {
    mockFetchResolving(mockResponse(401, { detail: 'Not authenticated' }));

    await expect(setPermission('user', 'section.tools', true, 'operator')).rejects.toMatchObject({ status: 401 });
    expect(notifyMock).toHaveBeenCalledTimes(1);
  });

  it('login 401 is a bad-credential error and does not clear an existing session', async () => {
    mockFetchResolving(mockResponse(401, { detail: 'Invalid credentials' }));

    await expect(loginUser('alice', 'wrong')).rejects.toMatchObject({ status: 401 });
    expect(notifyMock).not.toHaveBeenCalled();
  });

  it('first-admin setup forwards the explicit optional operator password', async () => {
    mockFetchResolving(mockResponse(200, { user: { id: 1, username: 'alice', role: 'admin' } }));

    await expect(setupUser('alice', 'account-secret', 'operator-secret')).resolves.toMatchObject({
      username: 'alice',
      role: 'admin',
    });
    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/auth/setup'),
      expect.objectContaining({
        body: JSON.stringify({
          username: 'alice',
          password: 'account-secret',
          operatorPassword: 'operator-secret',
        }),
      }),
    );
  });

  it('direct REST 423 preserves approvalId/retryAfterApproval as a typed continuation', async () => {
    mockFetchResolving(mockResponse(423, {
      detail: {
        error: 'security_guard_deferred',
        message: 'Approval required before creating the user',
        approvalId: 'approval-rest-1',
        retryAfterApproval: true,
      },
    }));

    await expect(createUser('bob', 'secret', 'user')).rejects.toMatchObject({
      status: 423,
      approvalId: 'approval-rest-1',
      retryAfterApproval: true,
      code: 'SECURITY_GUARD_DEFERRED',
    });
  });
});
