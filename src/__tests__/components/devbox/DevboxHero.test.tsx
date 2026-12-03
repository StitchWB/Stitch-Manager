import { describe, it, expect, jest, beforeEach } from '@jest/globals';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

jest.mock('@/lib/backend/core/invoke', () => ({
  safeInvoke: jest.fn(),
  safeInvokeWithRetry: jest.fn(),
  batchInvoke: jest.fn(),
  BackendError: class extends Error {},
}));

jest.mock('sonner', () => ({
  toast: { success: jest.fn(), error: jest.fn(), info: jest.fn(), warning: jest.fn() },
}));

import { safeInvoke } from '@/lib/backend/core/invoke';
import { t } from '@/lib/i18n';
import type { DevboxAccepted, DevboxActionStatus, DevboxVitalCard } from '@/lib/backend/modules/devbox';
import { DevboxHero } from '@/components/devbox/DevboxHero';
import type { UseDevboxConnectResult } from '@/components/devbox/useDevboxConnect';
import {
  agentPromptRoute,
  devboxCallArgs,
  devboxRouter,
  idleActionStatus,
  pageRoutes,
  promptWithClient,
  revealedAgentPromptFixture,
  runningJobFixture,
} from './devboxTestKit';

const invokeMock = safeInvoke as jest.Mock;

const healthyCards: DevboxVitalCard[] = [
  { id: 'profile', title: 'Profile', value: 'midsai', tone: 'ok' },
  { id: 'ingress', title: 'Ingress', value: 'up', tone: 'ok' },
  { id: 'bridge', title: 'Bridge', value: 'up', tone: 'ok' },
  { id: 'runner', title: 'Runner', value: 'up', tone: 'ok' },
];

const downCards: DevboxVitalCard[] = healthyCards.map(card =>
  card.id === 'profile' ? card : { ...card, value: 'down', tone: 'down' as const },
);

function connectFixture(overrides: Partial<UseDevboxConnectResult> = {}): UseDevboxConnectResult {
  return {
    activeProfile: 'midsai',
    handoffStale: false,
    connectionStale: false,
    resolvedUrl: 'https://devbox.example.test/p/8787/mcp',
    latency: 42,
    ...overrides,
  } as unknown as UseDevboxConnectResult;
}

function renderHero(props: Partial<Parameters<typeof DevboxHero>[0]> = {}) {
  const onAction = jest.fn((_action: Promise<DevboxAccepted>) => undefined);
  render(
    <DevboxHero
      connect={connectFixture()}
      cards={healthyCards}
      actionStatus={idleActionStatus}
      jobs={{ rows: [], bridge: 'up' }}
      events={[]}
      busy={false}
      pollError={null}
      onAction={onAction as unknown as (action: Promise<DevboxAccepted>) => void}
      {...props}
    />,
  );
  return { onAction };
}

beforeEach(() => {
  jest.clearAllMocks();
  localStorage.clear();
  invokeMock.mockImplementation(devboxRouter(pageRoutes()));
  Object.defineProperty(navigator, 'clipboard', {
    value: { writeText: jest.fn(async () => undefined) },
    configurable: true,
  });
});

describe('DevboxHero state machine', () => {
  it('STOPPED: shows one plain-language status and starts the stack from the hero', () => {
    const { onAction } = renderHero({ cards: downCards });

    expect(screen.getByTestId('devbox-hero').getAttribute('data-state')).toBe('stopped');
    expect(screen.getByTestId('devbox-hero-stopped').textContent).toContain(
      t('devboxPage.heroStoppedTitle'),
    );
    expect(screen.getByTestId('devbox-hero-stopped').textContent).toContain(
      t('devboxPage.heroStoppedSub'),
    );

    fireEvent.click(screen.getByTestId('devbox-hero-start'));
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(devboxCallArgs(invokeMock, 'stack_start')).toEqual([
      { name: 'midsai', preview: false },
    ]);
  });

  it('STARTING: shows the spinner state and live output lines from the current action payload', () => {
    const actionStatus: DevboxActionStatus = {
      busy: true,
      current: {
        id: 'act-start',
        cmd: 'stack_start',
        startedAt: 1791536987.76,
        payload: { output: 'pulling image\nstarting services\nwaiting for agent' },
      },
      recent: [],
    };
    renderHero({ cards: downCards, actionStatus, busy: true });

    expect(screen.getByTestId('devbox-hero').getAttribute('data-state')).toBe('starting');
    expect(screen.getByTestId('devbox-hero-starting').textContent).toContain(
      t('devboxPage.heroStartingTitle'),
    );
    expect(screen.getByTestId('devbox-hero-start-lines').textContent).toContain('waiting for agent');
  });

  it('READY: copies the universal agent instruction with the saved task draft', async () => {
    localStorage.setItem('devbox.taskDraft:midsai', 'Fix the failing test');
    invokeMock.mockImplementation(devboxRouter(pageRoutes({ agent_prompt: agentPromptRoute() })));
    renderHero();

    expect(screen.getByTestId('devbox-hero').getAttribute('data-state')).toBe('ready');
    expect(screen.getByTestId('devbox-hero-ready').textContent).toContain(
      t('devboxPage.heroReadyTitle'),
    );

    fireEvent.click(screen.getByTestId('devbox-hero-copy'));
    await waitFor(() => {
      expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
        promptWithClient(revealedAgentPromptFixture, 'universal'),
      );
    });
    expect(devboxCallArgs(invokeMock, 'agent_prompt')).toContainEqual({
      task: 'Fix the failing test',
      reveal: true,
      client: 'universal',
    });
  });

  it('WORKING: shows the green working state, activity time and collapsible technical details', () => {
    renderHero({ jobs: { rows: [runningJobFixture(1791536987.76)], bridge: 'up' } });

    expect(screen.getByTestId('devbox-hero').getAttribute('data-state')).toBe('working');
    expect(screen.getByTestId('devbox-hero-working').textContent).toContain(
      t('devboxPage.heroWorkingTitle'),
    );
    expect(screen.getByTestId('devbox-hero-last-activity')).toBeTruthy();
    expect(screen.getByTestId('devbox-hero-details').textContent).toContain(
      'https://devbox.example.test/p/8787/mcp',
    );
  });

  it('a stale session is not reported as working even when a job is present', () => {
    renderHero({
      connect: connectFixture({ connectionStale: true }),
      jobs: { rows: [runningJobFixture(1791536987.76)], bridge: 'up' },
    });

    expect(screen.getByTestId('devbox-hero').getAttribute('data-state')).toBe('ready');
  });
});
