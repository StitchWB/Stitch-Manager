import { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Briefcase,
  CheckCircle2,
  Circle,
  Loader2,
  ShieldCheck,
  XCircle,
} from 'lucide-react';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { ConfirmActionButton } from '@/components/ui/ConfirmActionButton';
import { EmptyState } from '@/components/ui/EmptyState';
import { Tooltip } from '@/components/ui/Tooltip';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import {
  devboxJobCancel,
  devboxTime,
  type DevboxAccepted,
  type DevboxActionStatus,
  type DevboxEventRow,
  type DevboxJobRow,
  type DevboxObserved,
  type DevboxOverviewGateway,
  type DevboxPermissionRow,
  type DevboxProfileRow,
  type DevboxVitalCard,
} from '@/lib/backend/modules/devbox';
import { DevboxHero } from './DevboxHero';
import { DevboxPrompt } from './DevboxPrompt';
import { DevboxSection } from './DevboxSection';
import { devboxEventText, devboxEventTone, type DevboxEventTone } from './eventLine';
import type { UseDevboxConnectResult } from './useDevboxConnect';

const RECENT_LIMIT = 6;
const JOBS_LIMIT = 10;
const STALE_EVENTS_SECONDS = 30 * 60;

const JOB_STATUS_KEY: Record<string, string> = {
  running: 'devboxPage.eventStatusRunning',
  pending: 'devboxPage.eventStatusRunning',
  started: 'devboxPage.eventStatusRunning',
  in_progress: 'devboxPage.eventStatusRunning',
  queued: 'devboxPage.agentJobQueued',
  completed: 'devboxPage.eventStatusDone',
  finished: 'devboxPage.eventStatusDone',
  done: 'devboxPage.eventStatusDone',
  succeeded: 'devboxPage.eventStatusDone',
  failed: 'devboxPage.eventStatusFailed',
  error: 'devboxPage.eventStatusFailed',
  cancelled: 'devboxPage.eventStatusCancelled',
  canceled: 'devboxPage.eventStatusCancelled',
  interrupted: 'devboxPage.eventStatusInterrupted',
  awaiting_permission: 'devboxPage.eventStatusAwaitingPermission',
};

const TONE_ICONS: Record<DevboxEventTone, typeof Activity> = {
  ok: CheckCircle2,
  failed: XCircle,
  running: Loader2,
  attention: AlertTriangle,
  other: Circle,
};

const TONE_CLASSES: Record<DevboxEventTone, string> = {
  ok: 'text-emerald-400',
  failed: 'text-red-400',
  running: 'text-indigo-300 animate-spin',
  attention: 'text-amber-300',
  other: 'text-slate-500',
};

function startedSeconds(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value > 10_000_000_000 ? value / 1000 : value;
  }
  if (typeof value === 'string') {
    const asNumber = Number(value);
    if (value.trim() !== '' && Number.isFinite(asNumber)) {
      return asNumber > 10_000_000_000 ? asNumber / 1000 : asNumber;
    }
    const parsed = Date.parse(value);
    return Number.isNaN(parsed) ? null : parsed / 1000;
  }
  return null;
}

function formatElapsed(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mmss = `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return h > 0 ? `${h}:${mmss}` : mmss;
}

function jobStatusLabel(status: string): string {
  const key = JOB_STATUS_KEY[status.toLowerCase()];
  return key ? t(key) : status;
}

function jobStatusClass(status: string): string {
  const normalized = status.toLowerCase();
  if (normalized === 'running' || normalized === 'in_progress' || normalized === 'started') {
    return 'text-indigo-300';
  }
  if (normalized === 'failed' || normalized === 'error') return 'text-red-300';
  if (normalized === 'awaiting_permission') return 'text-amber-300';
  return 'text-slate-400';
}

export interface DevboxAgentProps {
  connect: UseDevboxConnectResult;
  profiles: DevboxProfileRow[] | null;
  overviewCards: DevboxVitalCard[] | null;
  gateway: DevboxOverviewGateway | null;
  actionStatus: DevboxActionStatus | null;
  jobs: DevboxObserved<DevboxJobRow> | null;
  permissions: DevboxObserved<DevboxPermissionRow> | null;
  events: DevboxEventRow[];
  busy: boolean;
  pollError: string | null;
  onAction: (action: Promise<DevboxAccepted>) => void;
  onPermissionReply: (id: string, decision: 'once' | 'reject') => void;
  reloadTick?: number;
}

export function DevboxAgent({
  connect,
  profiles,
  overviewCards,
  gateway,
  actionStatus,
  jobs,
  permissions,
  events,
  busy,
  pollError,
  onAction,
  onPermissionReply,
  reloadTick = 0,
}: DevboxAgentProps) {
  const [now, setNow] = useState(() => Date.now());

  const jobRows = useMemo(() => (jobs?.rows ?? []).slice(-JOBS_LIMIT).reverse(), [jobs]);
  const allJobRows = useMemo(() => jobs?.rows ?? [], [jobs]);
  const permissionRows = permissions?.rows ?? [];
  const activeJob = useMemo(
    () => allJobRows.find(row => row.status === 'running') ?? allJobRows[0] ?? null,
    [allJobRows],
  );
  const hasRunningJob = allJobRows.some(row => row.status === 'running');

  useEffect(() => {
    if (!hasRunningJob) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [hasRunningJob]);

  const recentEvents = useMemo(() => events.slice(-RECENT_LIMIT).reverse(), [events]);

  const elapsedFor = (row: DevboxJobRow): string | null => {
    const started = startedSeconds(row.startedAt);
    return started === null ? null : formatElapsed(now / 1000 - started);
  };

  return (
    <div className="flex flex-col gap-4" data-testid="devbox-agent">
      <DevboxHero
        connect={connect}
        cards={overviewCards}
        actionStatus={actionStatus}
        jobs={jobs}
        events={events}
        busy={busy}
        pollError={pollError}
        onAction={onAction}
      />

      <DevboxPrompt
        profiles={profiles}
        overviewCards={overviewCards}
        gateway={gateway}
        actionStatus={actionStatus}
        onAction={onAction}
        reloadTick={reloadTick}
      />

      <DevboxSection
        title={t('devboxPage.agentPermissionsTitle')}
        testId="devbox-agent-permissions"
        actions={
          <Badge variant={permissionRows.length > 0 ? 'warning' : 'slate'} size="sm">
            {permissionRows.length}
          </Badge>
        }
        bodyClassName="flex flex-col gap-2"
      >
        {permissions?.bridge === 'down' && (
          <span className="text-2xs text-slate-400" data-testid="devbox-agent-permissions-degraded">
            {t('devboxPage.permissionsBridgeDown')}
          </span>
        )}
        {permissionRows.length === 0 ? (
          <EmptyState
            compact
            icon={ShieldCheck}
            title={t('devboxPage.agentPermissionsEmpty')}
          />
        ) : (
          permissionRows.map(row => (
            <div
              key={row.id}
              className="flex flex-col gap-1.5 rounded-lg border border-amber-500/25 bg-amber-500/[0.06] p-2.5"
              data-testid={`devbox-agent-permission-${row.id}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-xs font-medium text-amber-200">{row.tool}</span>
                <span className="shrink-0 text-2xs text-slate-400">
                  {devboxTime(row.startedAt)}
                </span>
              </div>
              <p className="text-2xs text-slate-300 break-words" title={row.summary}>
                {row.summary}
              </p>
              {row.source ? <span className="text-2xs text-slate-500">{row.source}</span> : null}
              <div className="mt-0.5 flex items-center gap-2">
                <Tooltip content={t('devboxPage.tipApproveOnce')}>
                  <Button
                    size="xs"
                    variant="primary"
                    disabled={busy || permissions?.bridge === 'down'}
                    data-testid={`devbox-permission-approve-${row.id}`}
                    onClick={() => onPermissionReply(row.id, 'once')}
                  >
                    {t('devboxPage.permissionApprove')}
                  </Button>
                </Tooltip>
                <ConfirmActionButton
                  size="xs"
                  variant="danger"
                  disabled={busy || permissions?.bridge === 'down'}
                  data-testid={`devbox-permission-reject-${row.id}`}
                  tooltip={t('devboxPage.tipReject')}
                  onConfirm={() => onPermissionReply(row.id, 'reject')}
                >
                  {t('devboxPage.reject')}
                </ConfirmActionButton>
              </div>
            </div>
          ))
        )}
      </DevboxSection>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2" data-testid="devbox-agent-activity">
        <DevboxSection
          title={t('devboxPage.agentJobsTitle')}
          testId="devbox-agent-jobs"
          bodyClassName="flex flex-col gap-2"
        >
          {jobs?.bridge === 'down' && (
            <span className="text-2xs text-slate-400" data-testid="devbox-agent-jobs-degraded">
              {t('devboxPage.jobsBridgeDown')}
            </span>
          )}
          {jobRows.length === 0 ? (
            <EmptyState compact icon={Briefcase} title={t('devboxPage.agentJobsEmpty')} />
          ) : (
            jobRows.map(row => {
              const elapsed = row.status === 'running' ? elapsedFor(row) : null;
              return (
                <div
                  key={row.id}
                  className={cn(
                    'flex flex-col gap-1.5 rounded-lg border border-white/10 bg-white/[0.02] p-2.5',
                    row.id === activeJob?.id && 'border-indigo-500/25 bg-indigo-500/[0.06]',
                  )}
                  data-testid={`devbox-agent-job-${row.id}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-xs font-medium text-slate-200">{row.tool}</span>
                    <span className="shrink-0 text-2xs text-slate-400">
                      {devboxTime(row.startedAt)}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="flex items-center gap-2 text-2xs text-slate-400">
                      <span
                        className={cn('font-medium', jobStatusClass(row.status))}
                        data-testid={`devbox-agent-job-status-${row.id}`}
                      >
                        {jobStatusLabel(row.status)}
                      </span>
                      {elapsed !== null && (
                        <span data-testid={`devbox-agent-job-elapsed-${row.id}`}>
                          {t('devboxPage.railElapsed', { elapsed })}
                        </span>
                      )}
                      {row.sessionId ? <span className="truncate">{row.sessionId}</span> : null}
                    </span>
                    {row.status === 'running' && (
                      <ConfirmActionButton
                        size="xs"
                        variant="danger"
                        disabled={busy}
                        data-testid={`devbox-job-cancel-${row.id}`}
                        tooltip={t('devboxPage.tipCancelJob')}
                        onConfirm={() => onAction(devboxJobCancel(row.id))}
                      >
                        {t('devboxPage.cancelJob')}
                      </ConfirmActionButton>
                    )}
                  </div>
                  {row.status === 'running' && (
                    <div className="h-0.5 w-full overflow-hidden rounded-full bg-white/5">
                      <div
                        className="h-full w-1/3 animate-pulse rounded-full bg-indigo-400/70"
                        data-testid={`devbox-agent-job-progress-${row.id}`}
                      />
                    </div>
                  )}
                </div>
              );
            })
          )}
        </DevboxSection>

        <DevboxSection
          title={t('devboxPage.agentRecentTitle')}
          testId="devbox-agent-recent"
          bodyClassName="flex flex-col gap-1"
        >
          {recentEvents.length === 0 ? (
            <EmptyState compact icon={Activity} title={t('devboxPage.agentRecentEmpty')} />
          ) : (
            <>
              {(() => {
                const newestMs = recentEvents
                  .map(row => startedSeconds(row.ts))
                  .filter((value): value is number => value !== null)
                  .sort((a, b) => b - a)[0];
                const isStale =
                  newestMs === undefined || Date.now() / 1000 - newestMs > STALE_EVENTS_SECONDS;
                return isStale ? (
                  <span className="pb-1 text-2xs text-slate-500" data-testid="devbox-agent-recent-stale">
                    {t('devboxPage.agentRecentStale')}
                  </span>
                ) : null;
              })()}
              {recentEvents.map((row, index) => {
              const tone = devboxEventTone(row);
              const Icon = TONE_ICONS[tone];
              return (
                <div
                  key={`${String(row.ts ?? index)}-${index}`}
                  className="relative flex items-center gap-2 py-1 text-2xs text-slate-400 after:absolute after:left-[5px] after:top-[10px] after:h-full after:w-px after:bg-white/10 last:after:hidden"
                  data-testid="devbox-agent-event-card"
                  title={devboxEventText(row)}
                >
                  <Icon
                    size={12}
                    className={cn('relative z-raised shrink-0 bg-void-base', TONE_CLASSES[tone])}
                    data-testid="devbox-agent-event-icon"
                    data-tone={tone}
                    aria-hidden
                  />
                  <span className="shrink-0 tabular-nums text-slate-500">
                    {devboxTime(row.ts)}
                  </span>
                  <span className="truncate">{devboxEventText(row)}</span>
                </div>
              );
              })}
            </>
          )}
        </DevboxSection>
      </div>
    </div>
  );
}
