import { safeInvoke } from '../core/invoke';
import { parseSecurityGuardParamsReview } from '@/lib/securityGuard/paramsReview';

export type SecurityGuardMode = 'off' | 'monitor' | 'alarm';

export interface SecurityGuardConfig {
  mode: SecurityGuardMode;
  notifyUi: boolean;
  notifyLog: boolean;
  minSeverity: 'low' | 'medium' | 'high' | 'critical';
}

export interface SecurityGuardEvent {
  id: string;
  timestamp: string;
  command: string;
  severity: string;
  categories: string[];
  reason: string;
  decision: string;
  mode: string;
  approvalId?: string | null;
}

export interface SecurityGuardApproval {
  id: string;
  fingerprint: string;
  command: string;
  callerRole?: string | null;
  callerUserId?: string | number | null;
  callerUsername?: string | null;
  severity: string;
  categories: string[];
  reason: string;
  paramsSummary: string;
  /** Parsed redacted review payload. The backend transport sends a JSON string. */
  paramsReview?: unknown;
  /** Original/canonical JSON text for the collapsed raw review. */
  paramsReviewRaw?: string | null;
  /** True when a non-empty backend paramsReview string was not valid JSON. */
  paramsReviewParseFailed?: boolean;
  createdAt: string;
  lastSeenAt?: string;
  attempts?: number;
  approvedAt?: string;
  rejectedAt?: string;
  expiresAt?: string;
  status: 'pending' | 'approved' | 'rejected';
}

function normalizeSecurityGuardApproval(item: SecurityGuardApproval): SecurityGuardApproval {
  const parsed = parseSecurityGuardParamsReview(item.paramsReview);
  return {
    ...item,
    paramsReview: parsed.value,
    paramsReviewRaw: parsed.raw,
    paramsReviewParseFailed: parsed.parseFailed,
  };
}

function normalizeSecurityGuardApprovalList(items: SecurityGuardApproval[]): SecurityGuardApproval[] {
  return Array.isArray(items) ? items.map(normalizeSecurityGuardApproval) : [];
}

function normalizeApprovalMutationResult<T extends { approval?: SecurityGuardApproval }>(result: T): T {
  return result?.approval
    ? { ...result, approval: normalizeSecurityGuardApproval(result.approval) }
    : result;
}

export async function getSecurityGuardStatus(): Promise<SecurityGuardConfig & {
  events: number;
  pending?: number;
  requiresOperatorProof?: boolean;
  operatorProofConfigured?: boolean;
  operatorProofSource?: 'dedicated' | 'account' | 'none';
  operatorPasswordConfigured?: boolean;
}> {
  return safeInvoke('security_guard_status', {}, { noCache: true });
}

export interface SecurityPostureWarning {
  code: string;
  severity: 'info' | 'warning' | 'critical' | string;
  message: string;
}

export interface SecurityPosture {
  profile: 'desktop' | 'desktop-protected' | 'vds';
  bindHost: string;
  bindExposure: 'loopback' | 'wildcard' | 'private' | 'public' | 'hostname' | 'non-loopback' | 'unknown' | string;
  authEnabled: boolean;
  authRequiredConfigured: boolean;
  authRequired: boolean;
  authPolicyAvailable: boolean;
  authHasUsers: boolean;
  authEnforceLogin: boolean;
  desktopMode: boolean;
  desktopTrustActive: boolean;
  proxyTrust: {
    configured: boolean;
    cidrCount: number;
    invalidCount: number;
    wildcard: boolean;
    scope: string;
  };
  proxyTrustConfigured: boolean;
  operatorSecretConfigured: boolean;
  operatorProofConfigured: boolean;
  operatorProofSource: 'dedicated' | 'account' | 'none' | 'unknown';
  guardMode: SecurityGuardMode | 'unknown';
  remoteSetupTokenConfigured: boolean;
  runtimeAvailable: boolean;
  warnings: SecurityPostureWarning[];
}

export async function getSecurityPosture(): Promise<SecurityPosture> {
  return safeInvoke('security_posture', {}, { noCache: true });
}

export async function updateSecurityGuardConfig(
  params: Partial<SecurityGuardConfig> & { operatorPassword?: string },
): Promise<SecurityGuardConfig> {
  return safeInvoke('security_guard_update_config', params, { noCache: true });
}

export async function listSecurityGuardEvents(limit = 100): Promise<SecurityGuardEvent[]> {
  return safeInvoke('security_guard_events', { limit }, { noCache: true });
}

export async function listSecurityGuardPending(limit = 100): Promise<SecurityGuardApproval[]> {
  const items = await safeInvoke<SecurityGuardApproval[]>('security_guard_pending', { limit }, { noCache: true });
  return normalizeSecurityGuardApprovalList(items);
}

export async function approveSecurityGuardAction(
  approvalId: string,
  operatorPassword?: string,
): Promise<{ success: boolean; retryCommand?: boolean; approval?: SecurityGuardApproval }> {
  const result = await safeInvoke<{ success: boolean; retryCommand?: boolean; approval?: SecurityGuardApproval }>(
    'security_guard_approve',
    { approvalId, operatorPassword },
    { noCache: true },
  );
  return normalizeApprovalMutationResult(result);
}

export async function rejectSecurityGuardAction(
  approvalId: string,
  operatorPassword?: string,
): Promise<{ success: boolean; approval?: SecurityGuardApproval }> {
  const result = await safeInvoke<{ success: boolean; approval?: SecurityGuardApproval }>(
    'security_guard_reject',
    { approvalId, operatorPassword },
    { noCache: true },
  );
  return normalizeApprovalMutationResult(result);
}

export async function setSecurityGuardOperatorPassword(
  newOperatorPassword: string,
  currentOperatorPassword?: string,
): Promise<{ success: boolean; operatorPasswordConfigured: boolean }> {
  return safeInvoke(
    'security_guard_set_operator_password',
    { newOperatorPassword, currentOperatorPassword, operatorInitiated: true },
    { noCache: true },
  );
}

export interface SecurityGuardContinuation {
  status: 'pending' | 'approved' | 'rejected' | 'consumed' | 'expired' | 'resolved';
  approvalId: string;
  command?: string;
  retryCommand?: boolean;
}

export async function getSecurityGuardContinuation(continuationId: string): Promise<SecurityGuardContinuation> {
  return safeInvoke('security_guard_continuation', { continuationId }, { noCache: true });
}
