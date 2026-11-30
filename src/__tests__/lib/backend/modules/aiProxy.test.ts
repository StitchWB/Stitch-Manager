/**
 * Contract tests for lib/Backend/modules/aiProxy.ts
 *
 * Minimal assertions only: lock down key command + nested arg shape.
 * Mocks global.fetch (HTTP backend via safeInvoke).
 */

import { describe, it, expect, jest, beforeEach, afterEach } from '@jest/globals';
import {
  getAvailableModels,
  getProviderCapabilities,
  scanAuthFiles,
  testProviderConnection,
} from '../../../../lib/backend/modules/aiProxy';

const originalFetch = globalThis.fetch;

const mockFetchOk = (data: unknown) => {
  globalThis.fetch = jest.fn<any>().mockResolvedValue({
    ok: true,
    status: 200,
    json: () => Promise.resolve(data),
  }) as unknown as typeof fetch;
};

describe('lib/Backend/modules/aiProxy', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('getAvailableModels invokes get_available_models with no args', async () => {
    mockFetchOk([]);

    await expect(getAvailableModels()).resolves.toEqual([]);
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/get_available_models',
      expect.objectContaining({ body: JSON.stringify({}) }),
    );
  });

  it('getProviderCapabilities invokes get_provider_capabilities with no args', async () => {
    mockFetchOk([]);

    await expect(getProviderCapabilities()).resolves.toEqual([]);
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/get_provider_capabilities',
      expect.objectContaining({ body: JSON.stringify({}) }),
    );
  });

  it('testProviderConnection invokes test_provider_connection with provider and modelId', async () => {
    const result = {
      success: true,
      provider: 'openai',
      modelId: 'gpt-4-turbo',
      message: 'ok',
    };
    mockFetchOk(result);

    await expect(testProviderConnection('openai', 'gpt-4-turbo')).resolves.toEqual(result);
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/test_provider_connection',
      expect.objectContaining({
        body: JSON.stringify({ provider: 'openai', model_id: 'gpt-4-turbo' }),
      }),
    );
  });

  it('scanAuthFiles invokes scan_auth_files with no args', async () => {
    mockFetchOk([]);

    await expect(scanAuthFiles()).resolves.toEqual([]);
    expect(globalThis.fetch).toHaveBeenCalledWith(
      '/api/scan_auth_files',
      expect.objectContaining({ body: JSON.stringify({}) }),
    );
  });
});
