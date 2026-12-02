import { toast } from 'sonner';
import { SecurityGuardDeferredError } from '@/lib/backend/core/types';
import { t } from '@/lib/i18n';

/** Deep link to the existing approval inbox inside Settings → System. */
export const SECURITY_GUARD_APPROVALS_PATH = '/settings?category=system&panel=security-guard#security-guard';
export const OPEN_SECURITY_GUARD_APPROVALS_EVENT = 'stitch:open-security-guard-approvals';

/** Ask the router-hosted app shell to open the approval inbox. */
export function openSecurityGuardApprovals(): void {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent(OPEN_SECURITY_GUARD_APPROVALS_EVENT));
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

/**
 * Build a typed continuation error from the structured 423 detail emitted by
 * either the command dispatcher or a direct REST endpoint. Returns null for
 * ordinary errors.
 */
export function securityGuardDeferredFromDetail(
  detail: unknown,
  fallbackMessage?: string,
  details?: unknown,
): SecurityGuardDeferredError | null {
  if (!isRecord(detail)) return null;
  if (detail.error !== 'security_guard_deferred') return null;
  if (typeof detail.approvalId !== 'string' || !detail.approvalId) return null;

  return new SecurityGuardDeferredError(
    typeof detail.message === 'string' && detail.message.trim()
      ? detail.message
      : fallbackMessage || t('settings.securityGuard.deferredFallback'),
    detail.approvalId,
    detail.retryAfterApproval === true,
    details ?? detail,
  );
}

/** Best-effort structural extraction for typed and direct-fetch errors. */
export function asSecurityGuardDeferredError(error: unknown): SecurityGuardDeferredError | null {
  if (error instanceof SecurityGuardDeferredError) return error;
  if (!isRecord(error)) return null;

  const direct = securityGuardDeferredFromDetail(error, undefined, error);
  if (direct) return direct;

  const detail = error.detail;
  const fromDetail = securityGuardDeferredFromDetail(detail, undefined, error);
  if (fromDetail) return fromDetail;

  // Some direct REST wrappers flatten the payload but retain the continuation
  // metadata on the Error object.
  if (
    error.code === 'SECURITY_GUARD_DEFERRED' &&
    typeof error.approvalId === 'string' &&
    error.approvalId
  ) {
    return new SecurityGuardDeferredError(
      typeof error.message === 'string' && error.message.trim()
        ? error.message
        : t('settings.securityGuard.deferredFallback'),
      error.approvalId,
      error.retryAfterApproval === true,
      error,
    );
  }
  return null;
}

/**
 * Show the canonical deferred-action explanation. The backend message remains
 * the toast title; the localized description is deliberately explicit that
 * secrets are not stored/replayed and the operator must retry manually.
 * Sonner de-duplicates repeat throws for the same approval through `id`.
 */
export function notifySecurityGuardDeferred(error: unknown): SecurityGuardDeferredError | null {
  const deferred = asSecurityGuardDeferredError(error);
  if (!deferred) return null;

  toast.warning(deferred.message, {
    id: `security-guard-deferred:${deferred.approvalId}`,
    description: deferred.retryAfterApproval
      ? t('settings.securityGuard.actionDeferredManualRetry')
      : t('settings.securityGuard.actionDeferredNoReplay'),
    action: {
      label: t('settings.securityGuard.reviewApproval'),
      onClick: openSecurityGuardApprovals,
    },
  });
  return deferred;
}

export type SecurityGuardDeferredEndpointError = SecurityGuardDeferredError & { status: number };

/**
 * Direct REST endpoints bypass safeInvoke but emit the same structured 423
 * detail. Convert that payload once here, attach the HTTP status expected by
 * callers, and emit the canonical approval/manual-retry toast. The details
 * deliberately include only endpoint + redacted backend detail — never the
 * caller's secret-bearing request body.
 */
export function securityGuardDeferredEndpointError(
  response: Pick<Response, 'status' | 'url'>,
  data: unknown,
  fallbackMessage?: string,
): SecurityGuardDeferredEndpointError | null {
  const detail = isRecord(data) ? data.detail : undefined;
  const deferred = securityGuardDeferredFromDetail(detail, fallbackMessage, {
    endpoint: response.url,
    detail,
  });
  if (!deferred) return null;
  notifySecurityGuardDeferred(deferred);
  return Object.assign(deferred, { status: response.status }) as SecurityGuardDeferredEndpointError;
}
