import { beforeEach, describe, expect, it, jest } from '@jest/globals';
import { fireEvent, render, screen } from '@testing-library/react';
import { LogDetailsPane } from '../../../components/logs/LogDetailsPane';
import { copyToClipboard } from '@/hooks/useCopyToClipboard';
import { useLogsStore, type LogEntry } from '../../../stores/logs';
import { useUIPreferencesStore } from '../../../stores/uiPreferences';

jest.mock('@/hooks/useCopyToClipboard', () => ({
  copyToClipboard: jest.fn(),
  useCopyToClipboard: () => ({ copy: jest.fn(), copied: false }),
}));

jest.mock('@/hooks/useMediaQuery', () => ({
  useMediaQuery: () => true,
}));

const copyMock = copyToClipboard as jest.Mock;

function selectLog(log: LogEntry): void {
  useLogsStore.setState({ logs: [log] });
  useUIPreferencesStore.setState(state => ({
    logsPage: { ...state.logsPage, selectedLogId: log.id },
  }));
}

function makeLog(overrides: Partial<LogEntry>): LogEntry {
  return {
    id: 'log-1',
    timestamp: '2026-01-01T00:00:00Z',
    level: 'info',
    source: 'test',
    message: 'ordinary message',
    ...overrides,
  };
}

describe('LogDetailsPane Copy JSON safeguards', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('uses confirmation and auto-clear when the JSON artifact contains token-like data', () => {
    selectLog(makeLog({ context: { response: { accessToken: 'secret-token-value' } } }));
    render(<LogDetailsPane onCopyMessage={jest.fn()} />);

    fireEvent.click(screen.getByRole('button', { name: 'Copy JSON' }));

    expect(copyMock).toHaveBeenCalledWith(
      expect.stringContaining('secret-token-value'),
      { sensitive: true, requireConfirmation: true, autoClear: true },
    );
  });

  it('keeps ordinary non-secret JSON copies on the normal clipboard path', () => {
    selectLog(makeLog({ context: { status: 'ok' } }));
    render(<LogDetailsPane onCopyMessage={jest.fn()} />);

    fireEvent.click(screen.getByRole('button', { name: 'Copy JSON' }));

    expect(copyMock).toHaveBeenCalledWith(
      expect.stringContaining('ordinary message'),
      { sensitive: false, requireConfirmation: false, autoClear: false },
    );
  });
});
