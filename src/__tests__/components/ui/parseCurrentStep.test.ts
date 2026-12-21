import { parseCurrentStep } from '../../../components/ui/MissionControlHUD';

type Level = 'info' | 'success' | 'error' | 'warn' | 'debug';

function log(message: string, level: Level = 'info', id = 0) {
  return { id: String(id), level, message, timestamp: new Date().toISOString() };
}

function vicenaFailureLogs() {
  return [
    log('Starting vicena registration (1 account)...', 'info', 1),
    log('Registering 1v34ydavid@whitebite.ru...', 'info', 2),
    log("Registration failed: provider 'vicena' not installed — install plugin", 'error', 3),
    log(
      'Debug JSON: {"success":false,"email":"1v34ydavid@whitebite.ru","password":null,"token":null,"refreshToken":null,"error":"provider not installed"}',
      'debug',
      4
    ),
    log('Registration complete: ✓ 0 created, ⊘ 0 skipped, ✗ 1 failed', 'info', 5),
  ];
}

describe('parseCurrentStep', () => {
  it('marks a fully failed run as failed at init — never all-green done', () => {
    const result = parseCurrentStep(vicenaFailureLogs(), false);
    expect(result.failed).toBe(true);
    expect(result.step).toBe('init');
  });

  it('does not let debug JSON payloads advance the step to token/auth', () => {
    const result = parseCurrentStep(vicenaFailureLogs(), false);
    expect(result.step).not.toBe('token');
    expect(result.step).not.toBe('auth');
  });

  it('returns done when at least one account was created', () => {
    const logs = [
      log('Starting kiro registration (1 account)...', 'info', 1),
      log('Account created user@example.com', 'info', 2),
      log('Registration complete: ✓ 1 created, ⊘ 0 skipped, ✗ 0 failed', 'info', 3),
    ];
    const result = parseCurrentStep(logs, false);
    expect(result).toEqual({ step: 'done', failed: false });
  });

  it('tracks the furthest reached step on mid-pipeline failure', () => {
    const logs = [
      log('Starting kiro registration (1 account)...', 'info', 1),
      log('Connected to IMAP inbox', 'info', 2),
      log('Opening browser window', 'info', 3),
      log('Registration failed: timeout waiting for signup form', 'error', 4),
      log('Registration complete: ✓ 0 created, ⊘ 0 skipped, ✗ 1 failed', 'info', 5),
    ];
    const result = parseCurrentStep(logs, false);
    expect(result.failed).toBe(true);
    // The error message itself names the failing step ('signup form') —
    // legitimate signal, the failure is reported where it happened.
    expect(result.step).toBe('auth');
  });

  it('stays at init for empty logs', () => {
    expect(parseCurrentStep([], true)).toEqual({ step: 'init', failed: false });
  });
});
