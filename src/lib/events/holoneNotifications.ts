import { listen, type UnlistenFn } from '@/lib/events';
import { appToast } from '@/lib/observability/toast';
import { t } from '@/lib/i18n';

interface HoloneFindingPayload {
  severity?: string;
  rule_id?: string;
  description?: string;
}

const TOAST_THROTTLE_MS = 5000;
export const HOLONE_TOAST_ENABLED_KEY = 'holone_toast_enabled';

/** Surface high-severity HoloNe findings even when the AI Hub page is not open. */
export function startHoloneNotifications(): UnlistenFn {
  let disposed = false;
  let stop: UnlistenFn | null = null;
  let lastToastAt = 0;

  void listen<{ findings?: HoloneFindingPayload[] }>('holone.alert', (event) => {
    if (localStorage.getItem(HOLONE_TOAST_ENABLED_KEY) === 'false') return;
    const findings = event.payload?.findings ?? [];
    const high = findings.filter(finding => finding.severity === 'HIGH');
    if (high.length === 0) return;

    const now = Date.now();
    if (now - lastToastAt < TOAST_THROTTLE_MS) return;
    lastToastAt = now;

    appToast.warning(
      t('aiHub.holone.toasts.threatDetected', {
        count: high.length,
        rule: high[0].rule_id ?? 'unknown',
      }),
      'holone',
    );
  }).then((unlisten) => {
    if (disposed) unlisten();
    else stop = unlisten;
  });

  return () => {
    disposed = true;
    stop?.();
  };
}
