import { safeInvoke } from '../core';

export interface OpenCodeGuardConfig {
  enabled: boolean;
  auto_resume: boolean;
  watch: boolean;
  port: number;
  poll_seconds: number;
  cooldown_seconds: number;
  hunt_gap_seconds: number;
  rewall_seconds: number;
  failed_hops_max: number;
  backoff_seconds: number;
  max_draws: number;
  verify_ip: boolean;
  wire_service: boolean;
  proactive_requests: number;
  proactive_age_seconds: number;
  [key: string]: unknown;
}

export interface OpenCodeGuardEvent {
  ts: string;
  kind: string;
  message: string;
  [key: string]: unknown;
}

export interface OpenCodeGuardStatus {
  running: boolean;
  proxy_running: boolean;
  proxy_port: number;
  upstream: string;
  rotating: boolean;
  last_exit_ip: string;
  proxy_stats: Record<string, number>;
  events: OpenCodeGuardEvent[];
}

export interface OpenCodeGuardState {
  config: OpenCodeGuardConfig;
  guard: OpenCodeGuardStatus;
}

export interface OpenCodeGuardActionResult {
  ok: boolean;
  error?: string;
  already?: boolean;
  proxy_port?: number;
  status?: OpenCodeGuardStatus;
  [key: string]: unknown;
}

export async function getOpenCodeGuardStatus(): Promise<OpenCodeGuardState> {
  return safeInvoke<OpenCodeGuardState>('get_opencode_guard_status');
}

export async function updateOpenCodeGuardConfig(
  config: Partial<OpenCodeGuardConfig>
): Promise<{ ok: boolean; config: OpenCodeGuardConfig }> {
  return safeInvoke<{ ok: boolean; config: OpenCodeGuardConfig }>(
    'update_opencode_guard_config',
    { config }
  );
}

export async function startOpenCodeGuard(
  config?: Partial<OpenCodeGuardConfig>
): Promise<OpenCodeGuardActionResult> {
  return safeInvoke<OpenCodeGuardActionResult>(
    'opencode_guard_start',
    config ? { config } : {}
  );
}

export async function stopOpenCodeGuard(): Promise<OpenCodeGuardActionResult> {
  return safeInvoke<OpenCodeGuardActionResult>('opencode_guard_stop');
}

export async function rotateOpenCodeGuard(
  reason = 'manual'
): Promise<OpenCodeGuardActionResult> {
  return safeInvoke<OpenCodeGuardActionResult>('opencode_guard_rotate', { reason });
}
