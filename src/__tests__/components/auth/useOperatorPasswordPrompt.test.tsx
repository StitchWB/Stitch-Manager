import { describe, it, expect, jest } from '@jest/globals';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useOperatorPasswordPrompt } from '../../../components/auth/useOperatorPasswordPrompt';

function Harness({ onResult }: { onResult: (value: string | null) => void }) {
  const prompt = useOperatorPasswordPrompt();
  return (
    <>
      <button
        type="button"
        onClick={() => {
          void prompt
            .requestPassword({ description: 'Delete alice' })
            .then(onResult);
        }}
      >
        Open prompt
      </button>
      {prompt.promptModal}
    </>
  );
}

describe('useOperatorPasswordPrompt', () => {
  it('uses a masked input, returns the password once, and clears it after submit', async () => {
    const onResult = jest.fn();
    render(<Harness onResult={onResult} />);

    fireEvent.click(screen.getByRole('button', { name: 'Open prompt' }));
    const input = await screen.findByLabelText(/Current operator\/account password/);
    expect(input).toHaveAttribute('type', 'password');
    expect(screen.getByText('Delete alice')).toBeTruthy();

    fireEvent.change(input, { target: { value: 'first-secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    await waitFor(() => expect(onResult).toHaveBeenCalledWith('first-secret'));
    expect(screen.queryByLabelText(/Current operator\/account password/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Open prompt' }));
    const reopened = await screen.findByLabelText(/Current operator\/account password/);
    expect(reopened).toHaveValue('');
  });

  it('resolves null and clears typed state after cancel', async () => {
    const onResult = jest.fn();
    render(<Harness onResult={onResult} />);

    fireEvent.click(screen.getByRole('button', { name: 'Open prompt' }));
    const input = await screen.findByLabelText(/Current operator\/account password/);
    fireEvent.change(input, { target: { value: 'cancelled-secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    await waitFor(() => expect(onResult).toHaveBeenCalledWith(null));
    expect(screen.queryByLabelText(/Current operator\/account password/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Open prompt' }));
    const reopened = await screen.findByLabelText(/Current operator\/account password/);
    expect(reopened).toHaveValue('');
  });
});
