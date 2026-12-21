import { describe, it, expect, jest, beforeEach } from '@jest/globals';
import { renderHook, act } from '@testing-library/react';

// babel-jest hoists jest.mock() above imports and forbids referencing
// out-of-scope variables inside the factory unless prefixed with `mock`.
const mockToastError = jest.fn();
jest.mock('sonner', () => ({
  toast: {
    error: (...args: any[]) => mockToastError(...args),
    success: jest.fn(),
    info: jest.fn(),
    warning: jest.fn(),
  },
}));

jest.mock('../../stores/registration', () => {
  const store = {
    addLog: jest.fn(),
    addHistoryEntry: jest.fn(),
    setActiveThreads: jest.fn(),
    setIsStopping: jest.fn(),
    setPipelineJobId: jest.fn(),
    setStructuredProgress: jest.fn(),
    activeThreads: [],
    isStopping: false,
  };
  const useRegistrationStore: any = (selector?: any) =>
    selector ? selector(store) : store;
  useRegistrationStore.getState = () => store;
  return { useRegistrationStore };
});

jest.mock('../../lib/backend', () => ({
  testImapConnection: jest.fn(async () => 'ok'),
  stopRegistration: jest.fn(async () => undefined),
}));

const mockRunRegistration = jest.fn();
jest.mock('../../pages/AutoReg/services', () => ({
  runRegistration: (...args: any[]) => mockRunRegistration(...args),
}));

import { useRegistrationFlow } from '../../pages/AutoReg/hooks/useRegistrationFlow';

describe('useRegistrationFlow', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (mockRunRegistration as any).mockResolvedValue({ successCount: 1, skipCount: 0, failCount: 0 });
  });

  it('allows tree provider (vani) and calls registration runner', async () => {
    const config: any = {
      provider: 'vani',
      count: 1,
      imap: { strategy: 'custom' },
      advanced: { delayBetweenAccounts: 1 },
    };

    const { result } = renderHook(() =>
      useRegistrationFlow({
        config,
        emailDomain: 'example.com',
        useRegistrationV2: false,
        canStart: true,
        onThreadsChange: () => undefined,
      })
    );

    await act(async () => {
      await result.current.handleStart();
    });

    expect(mockRunRegistration).toHaveBeenCalledTimes(1);
    expect(mockToastError).not.toHaveBeenCalledWith(
      'Provider not supported',
      expect.anything()
    );
  });

  it('preserves bespoke flow for openai provider', async () => {
    const config: any = {
      provider: 'openai',
      count: 2,
      imap: { strategy: 'custom' },
      advanced: { delayBetweenAccounts: 1 },
    };

    const { result } = renderHook(() =>
      useRegistrationFlow({
        config,
        emailDomain: 'example.com',
        useRegistrationV2: false,
        canStart: true,
        onThreadsChange: () => undefined,
      })
    );

    await act(async () => {
      await result.current.handleStart();
    });

    expect(mockRunRegistration).toHaveBeenCalledTimes(1);
    expect(mockRunRegistration).toHaveBeenCalledWith(
      expect.objectContaining({
        config: expect.objectContaining({ provider: 'openai', count: 2 }),
      })
    );
    expect(mockToastError).not.toHaveBeenCalledWith(
      'Provider not supported',
      expect.anything()
    );
  });
});
