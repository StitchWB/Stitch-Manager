import { describe, it, expect, jest, beforeEach, afterEach } from '@jest/globals';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import Setup from '../../pages/Setup';
import { useAuthStore } from '../../stores/auth';

const originalSetup = useAuthStore.getState().setup;

function fillRequiredAccountFields(): void {
  fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'alice' } });
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'account-secret' } });
  fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'account-secret' } });
}

describe('Setup first-admin operator password UX', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    useAuthStore.setState({
      setup: jest.fn(async () => true),
      busy: false,
      error: null,
      required: true,
      authView: 'setup',
    });
  });

  afterEach(() => {
    useAuthStore.setState({ setup: originalSetup, busy: false, error: null });
  });

  it('blocks submission when the optional operator password confirmation differs', async () => {
    render(<Setup />);
    fillRequiredAccountFields();
    fireEvent.change(screen.getByLabelText('Approval password (optional)'), {
      target: { value: 'operator-secret' },
    });
    fireEvent.change(screen.getByLabelText('Confirm approval password'), {
      target: { value: 'different-secret' },
    });

    fireEvent.click(screen.getByRole('button', { name: 'Create admin' }));

    expect(useAuthStore.getState().setup).not.toHaveBeenCalled();
    expect(await screen.findByRole('alert')).toHaveTextContent('Approval passwords do not match');
  });

  it('submits the explicit operator password only after confirmation matches', async () => {
    render(<Setup />);
    fillRequiredAccountFields();
    fireEvent.change(screen.getByLabelText('Approval password (optional)'), {
      target: { value: 'operator-secret' },
    });
    fireEvent.change(screen.getByLabelText('Confirm approval password'), {
      target: { value: 'operator-secret' },
    });

    fireEvent.click(screen.getByRole('button', { name: 'Create admin' }));

    await waitFor(() => {
      expect(useAuthStore.getState().setup).toHaveBeenCalledWith('alice', 'account-secret', 'operator-secret');
    });
  });

  it('omits the operator password when the optional fields are left empty', async () => {
    render(<Setup />);
    fillRequiredAccountFields();

    fireEvent.click(screen.getByRole('button', { name: 'Create admin' }));

    await waitFor(() => {
      expect(useAuthStore.getState().setup).toHaveBeenCalledWith('alice', 'account-secret', undefined);
    });
  });
});
