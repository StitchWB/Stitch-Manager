/**
 * Contract tests for settings payload minimization.
 *
 * update_settings is a backend batch upsert.  The frontend must send the
 * caller's actual patch rather than a merged full-settings snapshot, while
 * preserving explicitly requested security-control keys for the backend's
 * proof/approval policy.
 */

import { describe, it, expect, jest, beforeEach, afterEach } from '@jest/globals';
import { updateSettings } from '../../../../lib/backend/modules/settings';

jest.mock('@/lib/events', () => ({
  emit: jest.fn(() => Promise.resolve()),
}));

const originalFetch = globalThis.fetch;

const mockFetchOk = (data: unknown) => {
  globalThis.fetch = jest.fn<any>().mockResolvedValue({
    ok: true,
    status: 200,
    json: () => Promise.resolve(data),
  }) as unknown as typeof fetch;
};

describe('lib/backend/modules/settings updateSettings', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('sends exactly the ordinary patch without first reading or merging current settings', async () => {
    mockFetchOk({ theme: 'dark' });

    await updateSettings({ theme: 'dark' });

    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/update_settings',
      expect.objectContaining({ body: JSON.stringify({ settings: { theme: 'dark' } }) }),
    );
    expect(globalThis.fetch).not.toHaveBeenCalledWith(
      '/api/get_settings',
      expect.anything(),
    );
  });

  it('does not silently strip explicitly supplied security-control keys', async () => {
    mockFetchOk({ 'security.guard.mode': 'alarm' });
    const patch = { 'security.guard.mode': 'alarm' } as unknown as Parameters<typeof updateSettings>[0];

    await updateSettings(patch);

    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/update_settings',
      expect.objectContaining({
        body: JSON.stringify({ settings: { 'security.guard.mode': 'alarm' } }),
      }),
    );
  });
});
