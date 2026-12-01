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
  createdAt: string;
  status: 'pending' | 'approved' | 'rejected';
}

export async function getSecurityGuardStatus(): Promise<SecurityGuardConfig & { events: number }> {
  return safeInvoke('security_guard_status', {}, { noCache: true });
}

export async function updateSecurityGuardConfig(params: Partial<SecurityGuardConfig>): Promise<SecurityGuardConfig> {
  return safeInvoke('security_guard_update_config', params, { noCache: true });
}

export async function listSecurityGuardEvents(limit = 100): Promise<SecurityGuardEvent[]> {
  return safeInvoke('security_guard_events', { limit }, { noCache: true });
}

export async function listSecurityGuardPending(limit = 100): Promise<SecurityGuardApproval[]> {
  return safeInvoke('security_guard_pending', { limit }, { noCache: true });
}

export async function approveSecurityGuardAction(approvalId: string): Promise<{ success: boolean; retryCommand?: boolean }> {
  return safeInvoke('security_guard_approve', { approvalId }, { noCache: true });
}

export async function rejectSecurityGuardAction(approvalId: string): Promise<{ success: boolean }> {
  return safeInvoke('security_guard_reject', { approvalId }, { noCache: true });
}
