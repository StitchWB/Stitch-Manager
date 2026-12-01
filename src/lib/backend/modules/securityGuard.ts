import { safeInvoke } from '../core/invoke';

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
  severity: string;
  categories: string[];
  reason: string;
  paramsSummary: string;
  paramsReview?: Record<string, unknown> | null;
  createdAt: string;
  lastSeenAt?: string;
  attempts?: number;
  expiresAt?: string;
  status: 'pending' | 'approved' | 'rejected';
}

export async function getSecurityGuardStatus(): Promise<SecurityGuardConfig & {
  events: number;
  requiresOperatorProof?: boolean;
  operatorProofConfigured?: boolean;
  operatorProofSource?: 'dedicated' | 'account' | 'none';
  operatorPasswordConfigured?: boolean;
}> {
  return safeInvoke('security_guard_status', {}, { noCache: true });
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
  return safeInvoke('security_guard_pending', { limit }, { noCache: true });
}

export async function approveSecurityGuardAction(
  approvalId: string,
  operatorPassword?: string,
): Promise<{ success: boolean; retryCommand?: boolean }> {
  return safeInvoke('security_guard_approve', { approvalId, operatorPassword }, { noCache: true });
}

export async function rejectSecurityGuardAction(
  approvalId: string,
  operatorPassword?: string,
): Promise<{ success: boolean }> {
  return safeInvoke('security_guard_reject', { approvalId, operatorPassword }, { noCache: true });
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
