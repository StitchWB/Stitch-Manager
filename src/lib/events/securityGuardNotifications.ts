import { listen, type UnlistenFn } from '@/lib/events';
import { appToast } from '@/lib/observability/toast';
import { openSecurityGuardApprovals } from '@/lib/securityGuard/deferred';
import { t } from '@/lib/i18n';

interface SecurityGuardPayload {
  command?: string;
  severity?: string;
  reason?: string;
  decision?: string;
}

/** Surface security-guard alerts without interrupting long-running work. */
export function startSecurityGuardNotifications(): UnlistenFn {
  let disposed = false;
  const stops: UnlistenFn[] = [];

  void listen<SecurityGuardPayload>('security.guard.alert', (event) => {
    const data = event.payload ?? {};
    const severity = data.severity ?? 'medium';
    const command = data.command ?? 'unknown command';
    const reason = data.reason ?? 'security boundary event';
    const decision = data.decision === 'block' ? 'blocked' : data.decision === 'defer' ? 'deferred' : 'observed';
    const message = `Security guard ${decision} ${command}: ${reason}`;
    if (severity === 'critical' || severity === 'high') {
      appToast.warning(message, 'security-guard');
    } else {
      appToast.info(message, 'security-guard');
    }
  }).then((unlisten) => {
    if (disposed) unlisten();
    else stops.push(unlisten);
  });

  void listen<SecurityGuardPayload>('security.guard.approval_requested', (event) => {
    const data = event.payload ?? {};
    const command = data.command ?? 'unknown command';
    const reason = data.reason;
    appToast.warning(
      t('settings.securityGuard.approvalNotificationTitle', { command }),
      'security-guard-approval',
      {
        description: reason,
        action: {
          label: t('settings.securityGuard.reviewApproval'),
          onClick: openSecurityGuardApprovals,
        },
      },
    );
  }).then((unlisten) => {
    if (disposed) unlisten();
    else stops.push(unlisten);
  });

  return () => {
    disposed = true;
    for (const stop of stops) stop();
  };
}
