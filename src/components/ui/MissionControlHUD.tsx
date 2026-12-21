import { useMemo } from 'react';
import { cn, formatTime } from '../../lib/utils';
import { t } from '@/lib/i18n';
import { ProcessTimeline, type ProcessStep } from './ProcessTimeline';
import { LiveStatusCard, type LiveAction } from './LiveStatusCard';
import { SuccessCard } from './SuccessCard';
import { CompactLogFeed } from './CompactLogFeed';
import { Cpu, Globe, Timer } from 'lucide-react';

interface LogEntry {
  id: string;
  level: 'info' | 'success' | 'error' | 'warn' | 'debug';
  message: string;
  timestamp: string;
}

interface MissionControlHUDProps {
  logs: LogEntry[];
  isRunning?: boolean;
  canStart?: boolean;
  onStart?: () => void;
  onClear?: () => void;
  className?: string;
  activeProvider?: string;
  onProviderChange?: (provider: string) => void;
  showDebug?: boolean;
  onShowDebugChange?: (show: boolean) => void;
  hideTimeline?: boolean;
  /** Hide the short status strip when a container renders a fuller status card. */
  hideLiveStatus?: boolean;
  /** Structured backend progress events — authoritative step state that takes
   * precedence over log-keyword heuristics when present. */
  structuredProgress?: StructuredProgress | null;
}

// Parse log messages to determine progress and outcome. Two separate scans:
// the outcome scan classifies success/failure from summary lines and terminal
// log levels, the step scan finds the furthest stage reached. Debug lines and
// JSON result blobs are ignored for step detection — they mention 'token' and
// 'email' as payload keys even when the run died at init.
export interface TimelineProgress {
  step: ProcessStep;
  failed: boolean;
}

export function parseCurrentStep(logs: LogEntry[], isRunning: boolean): TimelineProgress {
  if (logs.length === 0) return { step: 'init', failed: false };

  const isArtifact = (log: LogEntry): boolean => {
    const trimmed = log.message.trimStart();
    return log.level === 'debug' || trimmed.startsWith('{');
  };

  // --- outcome scan (newest first) ---
  let failed = false;
  let succeeded = false;
  for (let i = logs.length - 1; i >= 0; i--) {
    const msg = logs[i].message.toLowerCase();
    if (msg.includes('registration complete')) {
      const createdMatch = logs[i].message.match(/✓\s*(\d+)/);
      const created = createdMatch ? parseInt(createdMatch[1], 10) : 0;
      if (created > 0) {
        succeeded = true;
      } else {
        failed = true;
      }
      break;
    }
    if (msg.includes('account created') || logs[i].level === 'success') {
      succeeded = true;
      break;
    }
    // A terminal error with no later success marks the run failed, unless a
    // newer summary already classified it.
    if (!isRunning && logs[i].level === 'error' && i === logs.length - 1) {
      failed = true;
    }
  }

  if (succeeded) return { step: 'done', failed: false };

  // --- step scan (newest first, artifacts excluded) ---
  let step: ProcessStep = 'init';
  for (let i = logs.length - 1; i >= 0; i--) {
    if (isArtifact(logs[i])) continue;
    const msg = logs[i].message.toLowerCase();
    if (msg.includes('registration complete')) continue;

    if (msg.includes('token') || msg.includes('refresh_token') || msg.includes('oauth callback')) {
      step = 'token';
      break;
    }
    if (
      msg.includes('verification') ||
      msg.includes('code found') ||
      msg.includes('entering code') ||
      msg.includes('verify') ||
      msg.includes('allow access')
    ) {
      step = 'verify';
      break;
    }
    if (
      msg.includes('entering') ||
      msg.includes('typing') ||
      msg.includes('password') ||
      msg.includes('signup') ||
      msg.includes('sign up') ||
      msg.includes('create account') ||
      msg.includes('form')
    ) {
      step = 'auth';
      break;
    }
    if (
      msg.includes('browser') ||
      msg.includes('chromium') ||
      msg.includes('headless') ||
      msg.includes('navigat') ||
      msg.includes('opening') ||
      msg.includes('window')
    ) {
      step = 'browser';
      break;
    }
    if (
      msg.includes('imap') ||
      msg.includes('inbox') ||
      msg.includes('mail') ||
      msg.includes('connected to imap') ||
      msg.includes('gmail')
    ) {
      step = 'imap';
      break;
    }
  }

  // 'email' keyword intentionally absent from auth detection: it matches
  // result-blob payloads and ordinary registering lines alike.
  return { step, failed };
}

// Backend step vocabulary (orchestrator + registration service) → timeline steps.
const STRUCTURED_STEP_MAP: Record<string, ProcessStep> = {
  start: 'init',
  email: 'imap',
  password: 'imap',
  browser: 'browser',
  registration: 'auth',
  verification: 'verify',
  verify: 'verify',
  token: 'token',
  store: 'token',
  complete: 'done',
  done: 'done',
};

export function mapStructuredStep(step: string): ProcessStep | null {
  return STRUCTURED_STEP_MAP[step.toLowerCase()] ?? null;
}

export interface StructuredProgress {
  step: string;
  message: string;
  ts: number;
}

/**
 * Merge structured backend progress with the log heuristic.
 * Structured events always win: they cannot misfire on payload text.
 * 'error'/'cancelled' carry no timeline position but force the failure visual.
 */
export function resolveTimelineState(
  logs: LogEntry[],
  isRunning: boolean,
  structuredProgress: StructuredProgress | null,
): TimelineProgress {
  const heuristic = parseCurrentStep(logs, isRunning);
  const terminal = structuredProgress?.step.toLowerCase();
  const failed = heuristic.failed || terminal === 'error' || terminal === 'cancelled';
  if (!structuredProgress || terminal === 'error' || terminal === 'cancelled') {
    return { step: heuristic.step, failed };
  }
  return { step: mapStructuredStep(structuredProgress.step) ?? heuristic.step, failed };
}

// Parse log message to determine live action
function parseLiveAction(
  logs: LogEntry[],
  isRunning: boolean
): { action: LiveAction; detail?: string } {
  // If running but no logs yet, show processing
  if (isRunning && logs.length === 0) {
    return { action: 'processing', detail: 'Starting...' };
  }

  if (logs.length === 0) return { action: 'idle' };

  const lastLog = logs[logs.length - 1];
  const msg = lastLog.message.toLowerCase();

  // Success
  if (lastLog.level === 'success' || msg.includes('account created')) {
    const emailMatch = lastLog.message.match(/([a-zA-Z0-9._+-]+@[a-zA-Z0-9._-]+\.[a-zA-Z]+)/);
    return { action: 'success', detail: emailMatch?.[1] };
  }

  // Error
  if (lastLog.level === 'error') {
    const msg = lastLog.message.toLowerCase();
    if (msg.includes('timed out') || msg.includes('timeout')) {
      return { action: 'warning', detail: lastLog.message.slice(0, 50) };
    }
    return { action: 'error', detail: lastLog.message.slice(0, 50) };
  }

  // Typing actions
  if (msg.includes('entering password') || msg.includes('typing password')) {
    const lengthMatch = msg.match(/(\d+)\s*char/);
    return {
      action: 'typing_password',
      detail: lengthMatch ? `${lengthMatch[1]} characters` : undefined,
    };
  }

  if (
    msg.includes('entering email') ||
    msg.includes('typing email') ||
    (msg.includes('entering') && msg.includes('@'))
  ) {
    return { action: 'typing_email' };
  }

  if (
    msg.includes('entering code') ||
    msg.includes('typing code') ||
    msg.includes('verification code')
  ) {
    const codeMatch = msg.match(/(\d{3}[-\s]?\d{3})/);
    return { action: 'typing_code', detail: codeMatch ? `Code: ${codeMatch[1]}` : undefined };
  }

  // Waiting for code
  if (msg.includes('waiting') && (msg.includes('code') || msg.includes('verification'))) {
    return { action: 'waiting_code', detail: 'Scanning inbox...' };
  }

  if (msg.includes('code found') || msg.includes('found code')) {
    const codeMatch = msg.match(/(\d{3}[-\s]?\d{3})/);
    return { action: 'typing_code', detail: codeMatch ? `Code: ${codeMatch[1]}` : 'Code received' };
  }

  // Verification
  if (msg.includes('verify') || msg.includes('allow access')) {
    return { action: 'verifying' };
  }

  // Token
  if (msg.includes('token') || msg.includes('oauth')) {
    return { action: 'getting_token' };
  }

  // Browser actions
  if (msg.includes('opening browser') || msg.includes('launching') || msg.includes('chromium')) {
    return { action: 'launching_browser' };
  }

  if (msg.includes('navigat') || msg.includes('loading page') || msg.includes('going to')) {
    return { action: 'navigating' };
  }

  // IMAP
  if (msg.includes('connecting') || msg.includes('imap')) {
    return { action: 'connecting', detail: 'IMAP server' };
  }

  if (msg.includes('scanning') || msg.includes('inbox') || msg.includes('checking mail')) {
    return { action: 'scanning_inbox' };
  }

  // If still running but no specific action, show processing (prevents flickering to idle)
  if (isRunning) {
    return { action: 'processing', detail: 'Working...' };
  }

  return { action: 'idle' };
}

// Extract successful accounts from logs
function extractSuccessAccounts(logs: LogEntry[]): string[] {
  const accounts: string[] = [];

  for (const log of logs) {
    if (log.level === 'success' && log.message.includes('@')) {
      const emailMatch = log.message.match(/([a-zA-Z0-9._+-]+@[a-zA-Z0-9._-]+\.[a-zA-Z]+)/);
      if (emailMatch && !accounts.includes(emailMatch[1])) {
        accounts.push(emailMatch[1]);
      }
    }
  }

  return accounts.slice(-3); // Show last 3
}

// Mini telemetry display
function TelemetryBar({ logs }: { logs: LogEntry[] }) {
  // Extract some stats from logs
  const stats = useMemo(() => {
    let proxyLocation = '';
    let browserStatus = '';

    for (const log of logs) {
      const msg = log.message;

      // Proxy/Geo detection
      if (msg.includes('Detected IP geo:') || msg.includes('PROFILE')) {
        const geoMatch = msg.match(/geo:\s*([^(]+)/i);
        if (geoMatch) proxyLocation = geoMatch[1].trim();
      }

      // Browser status
      if (msg.toLowerCase().includes('chromium') || msg.toLowerCase().includes('browser')) {
        if (
          msg.toLowerCase().includes('initialized') ||
          msg.toLowerCase().includes('successfully')
        ) {
          browserStatus = 'Active';
        }
      }
    }

    return { proxyLocation, browserStatus };
  }, [logs]);

  if (!stats.proxyLocation && !stats.browserStatus) return null;

  return (
    <div className="flex items-center gap-4 px-4 py-2 border-t border-white/5 text-[11px] text-slate-400">
      {stats.proxyLocation && (
        <div className="flex items-center gap-1.5">
          <Globe className="w-3 h-3" />
          <span>{stats.proxyLocation}</span>
        </div>
      )}
      {stats.browserStatus && (
        <div className="flex items-center gap-1.5">
          <Cpu className="w-3 h-3" />
          <span>{t('missionControl.browserStatus', { status: stats.browserStatus })}</span>
        </div>
      )}
      <div className="flex items-center gap-1.5 ml-auto">
        <Timer className="w-3 h-3" />
        <span>{formatTime(new Date(), { hour12: false })}</span>
      </div>
    </div>
  );
}

export function MissionControlHUD({
  logs,
  isRunning = false,
  canStart = true,
  onStart,
  onClear,
  className,
  activeProvider = 'all',
  onProviderChange,
  showDebug = false,
  onShowDebugChange,
  hideTimeline = false,
  hideLiveStatus = false,
  structuredProgress = null,
}: MissionControlHUDProps) {
  const { step: currentStep, failed: runFailed } = useMemo(
    () => resolveTimelineState(logs, isRunning, structuredProgress),
    [logs, isRunning, structuredProgress],
  );
  const { action, detail } = useMemo(() => parseLiveAction(logs, isRunning), [logs, isRunning]);
  const successAccounts = useMemo(() => extractSuccessAccounts(logs), [logs]);

  return (
    <div className={cn('flex flex-col h-full', className)}>
      {/* Timeline - Top (hidden when PipelineControls shows its own step progress) */}
      {!hideTimeline && (
        <div
          className="shrink-0 border-b border-white/5"
          style={{ background: 'rgba(0, 0, 0, 0.3)' }}
        >
          <ProcessTimeline currentStep={currentStep} failed={runFailed} />
        </div>
      )}

      {/* The console renders a full error card itself, so do not duplicate it with a truncated status strip. */}
      {!hideLiveStatus && (
        <div className="shrink-0">
          <LiveStatusCard action={action} detail={detail} onStart={onStart} canStart={canStart} />
        </div>
      )}

      {/* Success Strips - Compact, no padding */}
      {successAccounts.length > 0 && (
        <div className="shrink-0">
          {successAccounts.map(email => (
            <SuccessCard key={email} email={email} hasToken />
          ))}
        </div>
      )}

      {/* Compact Log Feed - Takes remaining space */}
      <div className="flex-1 min-h-0 border-t border-white/5">
        <CompactLogFeed
          logs={logs}
          onClear={onClear}
          activeProvider={activeProvider}
          onProviderChange={onProviderChange}
          showDebug={showDebug}
          onShowDebugChange={onShowDebugChange}
        />
      </div>

      {/* Telemetry Bar */}
      <TelemetryBar logs={logs} />
    </div>
  );
}
