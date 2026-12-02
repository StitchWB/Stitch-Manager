import { toast } from 'sonner';
import { SecurityGuardDeferredError } from '@/lib/backend/core/types';
import {
  asSecurityGuardDeferredError,
  notifySecurityGuardDeferred,
  securityGuardDeferredEndpointError,
  OPEN_SECURITY_GUARD_APPROVALS_EVENT,
} from '@/lib/securityGuard/deferred';

describe('security guard deferred UX helper', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('extracts structured direct REST detail without requiring the typed class', () => {
    const error = Object.assign(new Error('approval required'), {
      detail: {
        error: 'security_guard_deferred',
        approvalId: 'approval-direct-1',
        retryAfterApproval: true,
      },
    });

    const deferred = asSecurityGuardDeferredError(error);

    expect(deferred).toBeInstanceOf(SecurityGuardDeferredError);
    expect(deferred?.approvalId).toBe('approval-direct-1');
    expect(deferred?.retryAfterApproval).toBe(true);
  });

  it('shows manual-retry copy and an inbox action that emits the navigation event', () => {
    const warning = jest.spyOn(toast, 'warning').mockReturnValue('toast-id');
    const seen: string[] = [];
    const listener = () => seen.push('opened');
    window.addEventListener(OPEN_SECURITY_GUARD_APPROVALS_EVENT, listener);

    const deferred = notifySecurityGuardDeferred(
      new SecurityGuardDeferredError('Approval required', 'approval-ui-1', true),
    );

    expect(deferred?.approvalId).toBe('approval-ui-1');
    expect(warning).toHaveBeenCalledWith(
      'Approval required',
      expect.objectContaining({
        id: 'security-guard-deferred:approval-ui-1',
        description: expect.stringContaining('re-enter/retry the action'),
        action: expect.objectContaining({ label: 'Review approval' }),
      }),
    );

    const options = warning.mock.calls[0][1] as { action: { onClick: () => void } };
    options.action.onClick();
    expect(seen).toEqual(['opened']);
    window.removeEventListener(OPEN_SECURITY_GUARD_APPROVALS_EVENT, listener);
  });

  it('converts direct endpoint 423 payloads into typed errors with status attached', () => {
    const warning = jest.spyOn(toast, 'warning').mockReturnValue('toast-id');

    const deferred = securityGuardDeferredEndpointError(
      { status: 423, url: '/api/dist/revoke-code' },
      {
        detail: {
          error: 'security_guard_deferred',
          message: 'Security guard deferred revoke',
          approvalId: 'approval-endpoint-1',
          retryAfterApproval: true,
        },
      },
      'fallback',
    );

    expect(deferred).toMatchObject({
      status: 423,
      approvalId: 'approval-endpoint-1',
      retryAfterApproval: true,
    });
    expect(JSON.stringify(deferred?.details)).toContain('/api/dist/revoke-code');
    expect(warning).toHaveBeenCalledTimes(1);
  });
});
