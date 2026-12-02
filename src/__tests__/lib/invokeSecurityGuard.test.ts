import { safeInvoke, _resetForTests } from '@/lib/backend/core/invoke';
import { SecurityGuardDeferredError } from '@/lib/backend/core/types';

describe('safeInvoke security guard deferral', () => {
  beforeEach(() => {
    _resetForTests();
    jest.restoreAllMocks();
  });

  it('preserves approvalId as a typed continuation error', async () => {
    jest.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: false,
      status: 423,
      headers: { get: () => 'application/json' },
      json: async () => ({
        detail: {
          error: 'security_guard_deferred',
          message: 'Security guard deferred test',
          approvalId: 'approval-123',
          retryAfterApproval: true,
        },
      }),
    } as Response);

    const promise = safeInvoke('bulk_export_accounts', { provider: 'kiro', operatorPassword: 'one-time-secret' }, { noCache: true });
    await expect(promise).rejects.toBeInstanceOf(SecurityGuardDeferredError);
    await promise.catch((error) => {
      expect(error.approvalId).toBe('approval-123');
      expect(error.retryAfterApproval).toBe(true);
      expect(error.code).toBe('SECURITY_GUARD_DEFERRED');
      // Continuations are manual retry state, not replay state: the typed
      // error must not retain secret-bearing request arguments.
      expect(JSON.stringify(error.details)).not.toContain('one-time-secret');
    });
  });
});
