/**
 * resolveTimelineState — structured backend events must win over log heuristics,
 * and terminal error/cancelled steps must force the failure visual.
 *
 * Regression coverage for the honest-ui rework: before it, the timeline was
 * purely log-derived, so a failed run could render all-green and structured
 * backend events were ignored entirely.
 */

import {
  resolveTimelineState,
  mapStructuredStep,
} from '@/components/ui/MissionControlHUD';

describe('mapStructuredStep', () => {
  it('maps the backend step vocabulary to timeline steps', () => {
    expect(mapStructuredStep('start')).toBe('init');
    expect(mapStructuredStep('email')).toBe('imap');
    expect(mapStructuredStep('browser')).toBe('browser');
    expect(mapStructuredStep('registration')).toBe('auth');
    expect(mapStructuredStep('store')).toBe('token');
    expect(mapStructuredStep('complete')).toBe('done');
  });

  it('returns null for unknown steps', () => {
    expect(mapStructuredStep('whatever-new')).toBeNull();
  });
});

describe('resolveTimelineState', () => {
  const running = true;

  it('falls back to the heuristic when no structured progress exists', () => {
    const state = resolveTimelineState([], running, null);
    expect(state).toEqual({ step: 'init', failed: false });
  });

  it('structured step wins over the heuristic position', () => {
    // Logs mention nothing step-ish: heuristic would sit on init.
    const state = resolveTimelineState([], running, {
      step: 'registration',
      message: 'Running acme registration flow...',
      ts: Date.now(),
    });
    expect(state.step).toBe('auth');
    expect(state.failed).toBe(false);
  });

  it('error step forces failure even when heuristics see nothing wrong', () => {
    const state = resolveTimelineState([], running, {
      step: 'error',
      message: 'Registration failed: provider exploded',
      ts: Date.now(),
    });
    expect(state.failed).toBe(true);
    // error carries no position — the furthest heuristic step is kept
    expect(state.step).toBe('init');
  });

  it('cancelled step forces failure visual', () => {
    const state = resolveTimelineState([], running, {
      step: 'cancelled',
      message: 'Registration cancelled by user',
      ts: Date.now(),
    });
    expect(state.failed).toBe(true);
  });

  it('unknown structured steps fall back to the heuristic position', () => {
    const state = resolveTimelineState([], running, {
      step: 'brand-new-backend-step',
      message: 'future event',
      ts: Date.now(),
    });
    expect(state.step).toBe('init');
    expect(state.failed).toBe(false);
  });

  it('complete step drives the timeline to done', () => {
    const state = resolveTimelineState([], false, {
      step: 'complete',
      message: 'Registration complete: user@example.com',
      ts: Date.now(),
    });
    expect(state.step).toBe('done');
    expect(state.failed).toBe(false);
  });
});
