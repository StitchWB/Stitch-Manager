import { listen, type UnlistenFn } from '@/lib/events';
import { appToast } from '@/lib/observability/toast';

interface SecurityGuardPayload {
  command?: string;
  severity?: string;
  reason?: string;
  decision?: string;
}

/** Surface security-guard alerts without interrupting long-running work. */
export function startSecurityGuardNotifications(): UnlistenFn {
  let disposed = false;
  let stop: UnlistenFn | null = null;

  void listen<SecurityGuardPayload>('security.guard.alert', (event) => {
    const data = event.payload ?? {};
    const severity = data.severity ?? 'medium';
    const command = data.command ?? 'unknown command';
    const reason = data.reason ?? 'security boundary event';
    const decision = data.decision === 'block' ? 'blocked' : 'observed';
    const message = `Security guard ${decision} ${command}: ${reason}`;
    if (severity === 'critical' || severity === 'high') {
      appToast.warning(message, 'security-guard');
    } else {
      appToast.info(message, 'security-guard');
    }
  }).then((unlisten) => {
    if (disposed) unlisten();
    else stop = unlisten;
  });

  return () => {
    disposed = true;
    stop?.();
  };
}
