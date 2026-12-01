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
