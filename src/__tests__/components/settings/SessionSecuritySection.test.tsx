import { describe, it, expect, jest, beforeEach } from '@jest/globals';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SessionSecuritySection } from '../../../components/settings/SessionSecuritySection';
import {
  listSessions,
  revokeOtherSessions,
  revokeSession,
  type AuthSession,
} from '@/lib/backend/modules/auth';

jest.mock('@/lib/backend/modules/auth', () => ({
  listSessions: jest.fn(),
  revokeSession: jest.fn(),
  revokeOtherSessions: jest.fn(),
}));

jest.mock('sonner', () => ({
  toast: {
    success: jest.fn(),
    error: jest.fn(),
  },
}));

const listSessionsMock = listSessions as jest.Mock;
const revokeSessionMock = revokeSession as jest.Mock;
const revokeOtherSessionsMock = revokeOtherSessions as jest.Mock;

function sessionRow(id: number, current: boolean): AuthSession {
  return {
    id,
    user_id: 1,
    created_at: '2026-01-01T00:00:00Z',
    expires_at: '2026-01-08T00:00:00Z',
    absolute_expires_at: '2026-01-31T00:00:00Z',
    last_seen_at: '2026-01-01T01:00:00Z',
    user_agent: `TestAgent/${id}`,
    ip_address: '127.0.0.1',
    current,
  };
}

describe('SessionSecuritySection', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    listSessionsMock.mockResolvedValue([sessionRow(1, true), sessionRow(2, false)]);
    revokeSessionMock.mockResolvedValue({ current: false });
    revokeOtherSessionsMock.mockResolvedValue(1);
  });

  it('renders device metadata, marks the current session, and revokes another session', async () => {
    const user = userEvent.setup();
    render(<SessionSecuritySection />);

    const otherRow = await screen.findByTestId('session-row-2');
    expect(screen.getByTestId('session-security-section')).toBeInTheDocument();
    expect(screen.getByText('Current')).toBeInTheDocument();
    expect(otherRow).toHaveTextContent('TestAgent/2');
    expect(otherRow).toHaveTextContent('127.0.0.1');

    await user.click(within(otherRow).getByRole('button', { name: 'Revoke' }));

    await waitFor(() => expect(revokeSessionMock).toHaveBeenCalledWith(2));
    await waitFor(() => expect(listSessionsMock).toHaveBeenCalledTimes(2));
  });

  it('revokes all other sessions from the bulk action', async () => {
    const user = userEvent.setup();
    render(<SessionSecuritySection />);

    const bulkButton = await screen.findByRole('button', { name: 'Revoke other sessions' });
    await user.click(bulkButton);

    await waitFor(() => expect(revokeOtherSessionsMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(listSessionsMock).toHaveBeenCalledTimes(2));
  });
});
