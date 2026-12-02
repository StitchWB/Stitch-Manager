import { describe, it, expect, jest, beforeEach, afterEach } from '@jest/globals';
import {
  approveSecurityGuardAction,
  listSecurityGuardPending,
  type SecurityGuardApproval,
} from '../../../../lib/backend/modules/securityGuard';
import { _resetForTests } from '../../../../lib/backend/core/invoke';

const originalFetch = globalThis.fetch;

function approval(overrides: Partial<SecurityGuardApproval> = {}): SecurityGuardApproval {
  return {
    id: 'approval-1',
    fingerprint: 'fingerprint-123456',
    command: 'update_settings',
    callerRole: 'admin',
    callerUserId: 7,
    callerUsername: 'alice',
    severity: 'high',
    categories: ['settings'],
    reason: 'security-control mutation',
    paramsSummary: 'provider=kiro',
    paramsReview: JSON.stringify({ token: '[REDACTED]', nested: { count: 2 } }),
    createdAt: '2026-01-01T00:00:00Z',
    attempts: 2,
    status: 'pending',
    ...overrides,
  };
}

function mockFetchOk(data: unknown): void {
  globalThis.fetch = jest.fn<any>().mockResolvedValue({
    ok: true,
    status: 200,
    json: () => Promise.resolve(data),
  }) as unknown as typeof fetch;
}

describe('securityGuard backend module approval normalization', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    _resetForTests();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('parses paramsReview JSON strings in pending inbox rows exactly once', async () => {
    const raw = approval().paramsReview as string;
    mockFetchOk([approval()]);

    const rows = await listSecurityGuardPending();

    expect(rows).toHaveLength(1);
    expect(rows[0].paramsReview).toEqual({ token: '[REDACTED]', nested: { count: 2 } });
    expect(rows[0].paramsReviewRaw).toBe(raw);
    expect(rows[0].paramsReviewParseFailed).toBe(false);
    expect(rows[0].callerUsername).toBe('alice');
    expect(rows[0].attempts).toBe(2);
  });

  it('normalizes the approval record embedded in an approve response', async () => {
    const raw = JSON.stringify({ setting: 'security.guard.mode', value: 'monitor' });
    mockFetchOk({
      success: true,
      retryCommand: true,
      approval: approval({
        status: 'approved',
        paramsReview: raw,
        approvedAt: '2026-01-01T00:05:00Z',
        expiresAt: '2026-01-01T00:15:00Z',
      }),
    });

    const result = await approveSecurityGuardAction('approval-1', 'operator-password');

    expect(result.retryCommand).toBe(true);
    expect(result.approval?.status).toBe('approved');
    expect(result.approval?.expiresAt).toBe('2026-01-01T00:15:00Z');
    expect(result.approval?.paramsReview).toEqual({ setting: 'security.guard.mode', value: 'monitor' });
    expect(result.approval?.paramsReviewRaw).toBe(raw);
  });
});
