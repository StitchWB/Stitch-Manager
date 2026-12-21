import { fireEvent, render, screen } from '@testing-library/react';
import {
  migrateLegacyOverrides,
  migrateLegacyStepOverride,
  pipelineOverrideKey,
  PipelineStepConfigPanel,
  STORAGE_KEY_PAUSE,
  type PipelineStepOverride,
} from '../../../components/registration/PipelineStepConfigPanel';

const signupStep: PipelineStepOverride = {
  id: 'signup',
  label: 'Signup',
  enabled: true,
  pauseAfter: false,
  skippable: true,
};

describe('pipeline step override keys', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('builds provider-scoped override keys', () => {
    expect(pipelineOverrideKey('fireworks', 'signup')).toBe('fireworks:signup');
  });

  it('migrates a legacy global override to independent provider copies', () => {
    const migrated = migrateLegacyStepOverride(
      {
        signup: false,
        'fireworks:signup': true,
      },
      'signup',
    );

    expect(migrated.signup).toBeUndefined();
    expect(migrated['fireworks:signup']).toBe(true);
    expect(migrated['qoder:signup']).toBe(false);
    expect(migrated['v0_app:signup']).toBe(false);
  });

  it('migrates every known legacy bare step id in a stored map', () => {
    const migrated = migrateLegacyOverrides({ signup: false, onboarding: true });

    expect(migrated.signup).toBeUndefined();
    expect(migrated.onboarding).toBeUndefined();
    expect(migrated['fireworks:signup']).toBe(false);
    expect(migrated['fireworks:onboarding']).toBe(true);
    expect(migrated['v0_app:onboarding']).toBe(true);
  });

  it('persists pause overrides under the provider-scoped key', () => {
    render(
      <PipelineStepConfigPanel
        provider="fireworks"
        steps={[signupStep]}
        onChange={() => undefined}
        onBack={() => undefined}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Pause after this step' }));

    const stored = JSON.parse(localStorage.getItem(STORAGE_KEY_PAUSE) || '{}') as Record<string, boolean>;
    expect(stored['fireworks:signup']).toBe(true);
    expect(stored.signup).toBeUndefined();
  });
});
