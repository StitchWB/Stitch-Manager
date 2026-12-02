import { describe, it, expect, jest, beforeEach } from '@jest/globals';
import { render, screen, waitFor } from '@testing-library/react';
import { SecurityGuardSection } from '../../../components/settings/SecurityGuardSection';
import {
  getSecurityGuardStatus,
  listSecurityGuardEvents,
  listSecurityGuardPending,
} from '@/lib/backend/modules/securityGuard';

jest.mock('@/lib/events', () => ({
  listen: jest.fn(async () => jest.fn()),
}));

jest.mock('@/lib/backend/modules/securityGuard', () => ({
  approveSecurityGuardAction: jest.fn(),
  getSecurityGuardStatus: jest.fn(),
  listSecurityGuardEvents: jest.fn(),
  listSecurityGuardPending: jest.fn(),
  rejectSecurityGuardAction: jest.fn(),
  setSecurityGuardOperatorPassword: jest.fn(),
  updateSecurityGuardConfig: jest.fn(),
}));

const statusMock = getSecurityGuardStatus as jest.Mock;
const eventsMock = listSecurityGuardEvents as jest.Mock;
const pendingMock = listSecurityGuardPending as jest.Mock;

describe('SecurityGuardSection approval inbox rendering', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    statusMock.mockResolvedValue({
      mode: 'monitor',
      notifyUi: true,
      notifyLog: true,
      minSeverity: 'medium',
      events: 0,
      pending: 1,
      requiresOperatorProof: true,
      operatorProofConfigured: true,
      operatorProofSource: 'dedicated',
    });
    eventsMock.mockResolvedValue([]);
  });

  it('renders caller metadata, age/attempts, and structured redacted review parameters', async () => {
    pendingMock.mockResolvedValue([
      {
        id: 'approval-render-1',
        fingerprint: 'abcdef1234567890',
        command: 'update_settings',
        callerRole: 'admin',
        callerUserId: 7,
        callerUsername: 'alice',
        severity: 'high',
        categories: ['settings'],
        reason: 'security-control mutation',
        paramsSummary: '{"token":"[REDACTED]"}',
        paramsReview: {
          _caller_user_id: 7,
          token: '[REDACTED]',
          nested: { enabled: true },
        },
        createdAt: new Date(Date.now() - 5 * 60_000).toISOString(),
        lastSeenAt: new Date(Date.now() - 60_000).toISOString(),
        attempts: 2,
        status: 'pending',
      },
    ]);

    render(<SecurityGuardSection />);

    await waitFor(() => expect(screen.getByText('update_settings')).toBeInTheDocument());
    expect(screen.getByText('alice')).toBeInTheDocument();
    expect(screen.getByText(/caller id/)).toHaveTextContent('caller id: 7');
    expect(screen.getByText(/role/)).toHaveTextContent('role: admin');
    expect(screen.getByText(/Pending for/)).toBeInTheDocument();
    expect(screen.getByText(/2 attempts/)).toBeInTheDocument();
    expect(screen.getByTestId('params-review-structured')).toHaveTextContent('[REDACTED]');
    expect(screen.getByTestId('params-review-structured')).not.toHaveTextContent('_caller_user_id');
    expect(screen.getByTestId('params-review-structured')).toHaveTextContent('"enabled": true');
  });
});
