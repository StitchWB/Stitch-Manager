import { appToast } from '@/lib/observability/toast';
import { t } from '@/lib/i18n';
import type { DevboxAccepted } from '@/lib/backend/modules/devbox';

const STALE_PERMISSION_REASON = /no pending permission matches/;

export function isStalePermissionReason(reason: string | undefined): boolean {
  return typeof reason === 'string' && STALE_PERMISSION_REASON.test(reason);
}

/**
 * runDevboxAction — единственная воронка для всех контрольных действий devbox.
 * HTTP 200 НЕ значит успех: accepted !== true (или кривой ответ без accepted)
 * обязан стать error-тостом, а не «в очереди». Возвращает actionId для
 * корреляции с action_status.recent[] либо null при отказе/ошибке.
 */
export async function runDevboxAction(
  action: Promise<DevboxAccepted>,
  onAccepted?: () => void,
  onStale?: () => void,
): Promise<string | null> {
  try {
    const result = await action;
    if (!result || result.accepted !== true) {
      if (result && isStalePermissionReason(result.reason)) {
        appToast.info(t('devboxPage.permissionStale'));
        onStale?.();
        return null;
      }
      appToast.error((result && result.reason) || t('pluginUi.actionFailed'));
      return null;
    }
    appToast.info(t('devboxPage.queued'));
    onAccepted?.();
    return typeof result.actionId === 'string' && result.actionId !== '' ? result.actionId : 'accepted';
  } catch (err) {
    appToast.error(err instanceof Error ? err.message : t('pluginUi.actionFailed'));
    return null;
  }
}
