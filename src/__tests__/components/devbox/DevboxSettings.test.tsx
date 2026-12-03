import { describe, it, expect, jest, beforeEach } from '@jest/globals';
import { fireEvent, render, screen } from '@testing-library/react';

jest.mock('@/lib/backend/core/invoke', () => ({
  safeInvoke: jest.fn(async () => ({ accepted: true, actionId: 'act-doctor' })),
  safeInvokeWithRetry: jest.fn(),
  batchInvoke: jest.fn(),
  BackendError: class extends Error {},
}));

jest.mock('@/components/devbox/DevboxConnect', () => ({
  DevboxConnect: ({ showTokens, showChecks }: { showTokens?: boolean; showChecks?: boolean }) => (
    <div
      data-testid="settings-connect-stub"
      data-show-tokens={String(showTokens)}
      data-show-checks={String(showChecks)}
    />
  ),
}));

jest.mock('@/components/devbox/DevboxTokens', () => ({
  DevboxTokens: () => <div data-testid="settings-tokens-stub" />,
}));

jest.mock('@/components/devbox/DevboxServices', () => ({
  DevboxServices: ({ embedded }: { embedded?: boolean }) => (
    <div data-testid="settings-services-stub" data-embedded={String(embedded)} />
  ),
}));

jest.mock('@/components/devbox/DevboxLogs', () => ({
  DevboxLogs: () => <div data-testid="settings-logs-stub" />,
}));

import type { DevboxAccepted } from '@/lib/backend/modules/devbox';
import { DevboxSettings, type DevboxSettingsProps } from '@/components/devbox/DevboxSettings';
import type { UseDevboxConnectResult } from '@/components/devbox/useDevboxConnect';
import { connectionFailFixture, connectionOkFixture } from './devboxTestKit';

function connectFixture(overrides: Partial<UseDevboxConnectResult> = {}): UseDevboxConnectResult {
  return {
    probe: { result: connectionOkFixture, checkedAt: Date.now() - 120_000, signature: 'sig' },
    probeResult: connectionOkFixture,
    probeOk: true,
    probeStale: false,
    checking: false,
    pathHealth: 'live',
    blockedReason: null,
    runCheck: jest.fn(),
    ...overrides,
  } as unknown as UseDevboxConnectResult;
}

function renderSettings(props: Partial<DevboxSettingsProps> = {}) {
  const onAction = jest.fn((_action: Promise<DevboxAccepted>) => undefined);
  const connect = props.connect ?? connectFixture();
  render(
    <DevboxSettings
      connect={connect}
      cards={[]}
      gateway={null}
      events={[]}
      recent={[]}
      busy={false}
      pendingPermissions={0}
      pollError={null}
      onAction={onAction as unknown as (action: Promise<DevboxAccepted>) => void}
      onOpenTab={jest.fn()}
      onConfigureMcp={jest.fn()}
      onChanged={jest.fn()}
      onRetryPoll={jest.fn()}
      {...props}
    />,
  );
  return { onAction, connect };
}

beforeEach(() => {
  jest.clearAllMocks();
});

describe('DevboxSettings structure', () => {
  it('shows one compact health line with one check action', () => {
    const { connect } = renderSettings();

    expect(screen.getByTestId('devbox-settings-health-text').textContent).toContain(
      'Connection is working',
    );
    expect(screen.getAllByTestId('devbox-settings-check')).toHaveLength(1);

    fireEvent.click(screen.getByTestId('devbox-settings-check'));
    expect(connect.runCheck).toHaveBeenCalledTimes(1);
  });

  it('keeps all sections collapsed by default and lazy-mounts their content', () => {
    renderSettings();

    expect(screen.queryByTestId('settings-connect-stub')).toBeNull();
    expect(screen.queryByTestId('settings-tokens-stub')).toBeNull();
    expect(screen.queryByTestId('settings-services-stub')).toBeNull();
    expect(screen.queryByTestId('settings-logs-stub')).toBeNull();

    fireEvent.click(screen.getByTestId('devbox-settings-tokens-toggle'));
    expect(screen.getByTestId('settings-tokens-stub')).toBeTruthy();

    fireEvent.click(screen.getByTestId('devbox-settings-diagnostics-toggle'));
    expect(screen.getByTestId('settings-services-stub').getAttribute('data-embedded')).toBe('true');

    fireEvent.click(screen.getByTestId('devbox-settings-logs-toggle'));
    expect(screen.getByTestId('settings-logs-stub')).toBeTruthy();
  });

  it('auto-expands only the connection section when the probe is failing', () => {
    renderSettings({
      connect: connectFixture({
        probe: { result: connectionFailFixture, checkedAt: Date.now(), signature: 'sig' },
        probeResult: connectionFailFixture,
        probeOk: false,
        pathHealth: 'failed',
      }),
    });

    expect(screen.getByTestId('devbox-settings-health-text').textContent).toContain(
      'No connection to the machine',
    );
    const connectStub = screen.getByTestId('settings-connect-stub');
    expect(connectStub.getAttribute('data-show-tokens')).toBe('false');
    expect(connectStub.getAttribute('data-show-checks')).toBe('false');
    expect(screen.queryByTestId('settings-tokens-stub')).toBeNull();
  });

  it('runs doctor from diagnostics through the page action pipeline', () => {
    const { onAction } = renderSettings();

    fireEvent.click(screen.getByTestId('devbox-settings-diagnostics-toggle'));
    fireEvent.click(screen.getByTestId('devbox-settings-doctor'));

    expect(onAction).toHaveBeenCalledTimes(1);
  });
});
